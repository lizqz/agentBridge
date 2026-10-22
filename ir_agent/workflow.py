"""LangGraph workflow from interface document to validated Java skeleton."""

from __future__ import annotations

import argparse
import json
import operator
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from core.llm import call_chat_completion
from ir_agent import __version__
from ir_engine.common import DEFAULT_SCHEMA, write_text
from ir_engine.generator import generate_project
from ir_engine.validator import validate_project
from ir_pipeline.confirmation import (
    load_confirmation_artifact,
    validate_confirmed_ir,
)
from ir_pipeline.decision import decide_complete_ir
from ir_pipeline.extractor import extract_document_to_ir
from ir_pipeline.normalizer import normalize_evidence
from ir_pipeline.quality_gate import run_quality_gate

RUN_MARKER = ".ir-agent-run"
WORKFLOW_REPORT = "workflow-report.json"


class AdapterWorkflowState(TypedDict, total=False):
    documentPath: str
    runDir: str
    threadId: str
    schemaPath: str
    maxExtractionAttempts: int
    maxGenerationAttempts: int
    normalizerReport: dict[str, Any]
    normalizerReportPath: str
    gateReport: dict[str, Any]
    gateReportPath: str
    extractionArtifact: dict[str, Any]
    extractionArtifactPath: str
    confirmedIr: dict[str, Any]
    confirmedIrPath: str
    completeIr: dict[str, Any]
    completeIrPath: str
    decisionReport: dict[str, Any]
    decisionReportPath: str
    generationManifest: dict[str, Any]
    generatedProjectPath: str
    generationAttempts: int
    validationReport: dict[str, Any]
    validationReportPath: str
    validationPassed: bool
    status: str
    failureDetails: list[dict[str, Any]]
    events: Annotated[list[dict[str, Any]], operator.add]


@dataclass(frozen=True)
class WorkflowServices:
    llm_callable: Callable[[list[dict[str, str]]], Any] = call_chat_completion
    extract: Callable[..., dict[str, Any]] = extract_document_to_ir
    decide: Callable[..., Any] = decide_complete_ir
    generate: Callable[..., dict[str, Any]] = generate_project
    validate: Callable[..., dict[str, Any]] = validate_project
    normalize: Callable[..., tuple[Any, dict[str, Any]]] = normalize_evidence
    run_gate: Callable[..., dict[str, Any]] = run_quality_gate
    # Deterministic protocol evidence checks still run during extraction. The
    # natural-language contradiction scan is advisory and costs another model
    # request, so callers must opt into it explicitly.
    scan_semantic_consistency: bool = False


@dataclass(frozen=True)
class WorkflowSession:
    """A paused in-process graph session that can be resumed by a web request."""

    graph: Any
    config: dict[str, Any]
    run_dir: Path
    interrupt_payload: dict[str, Any]


def _json_file(path: Path, value: Any) -> str:
    write_text(
        path.resolve(),
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return str(path.resolve())


def _event(node: str, status: str, **details: Any) -> list[dict[str, Any]]:
    return [{"node": node, "status": status, **details}]


def _validation_failures(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "checkId": check.get("id"),
            "checkName": check.get("name"),
            "issues": check.get("issues", []),
        }
        for check in report.get("checks", [])
        if not check.get("passed")
    ]


def build_workflow(
    services: WorkflowServices | None = None,
) -> StateGraph:
    """Build nodes 0-5 and the node-5-to-node-4 bounded retry route."""
    services = services or WorkflowServices()

    def normalize_node(state: AdapterWorkflowState) -> dict[str, Any]:
        """阶段 ⓪：Normalizer 预处理（纯规则引擎，不调用 LLM）。"""
        from ir_pipeline.document import load_document_evidence
        evidence = load_document_evidence(Path(state["documentPath"]))
        normalized, report = services.normalize(evidence)
        path = Path(state["runDir"]) / "node0-normalizer.json"
        return {
            "normalizerReport": report.to_dict() if hasattr(report, "to_dict") else report,
            "normalizerReportPath": _json_file(path, report.to_dict() if hasattr(report, "to_dict") else report),
            "status": "normalized",
            "events": _event(
                "node0_normalize",
                "completed",
                rulesApplied=len(report.rules_applied) if hasattr(report, "rules_applied") else 0,
                changes=len(report.changes) if hasattr(report, "changes") else 0,
            ),
        }

    def quality_gate_node(state: AdapterWorkflowState) -> dict[str, Any]:
        """阶段 ⓪.5：文档质量门禁（纯规则引擎，不调用 LLM）。"""
        from ir_pipeline.document import load_document_evidence
        evidence = load_document_evidence(Path(state["documentPath"]))
        normalizer_report_dict = state.get("normalizerReport", {})
        # 用 dataclass 形式传入（如有必要）
        report = services.run_gate(evidence)
        path = Path(state["runDir"]) / "node0.5-gate.json"
        gate_dict = report.to_dict() if hasattr(report, "to_dict") else report
        return {
            "gateReport": gate_dict,
            "gateReportPath": _json_file(path, gate_dict),
            "status": "gate_passed" if gate_dict.get("action") == "accept" else "gate_rejected",
            "events": _event(
                "node0.5_quality_gate",
                gate_dict.get("action", "accept"),
                completeness=gate_dict.get("completeness", {}).get("canProceed", True),
            ),
        }

    def extract_node(state: AdapterWorkflowState) -> dict[str, Any]:
        artifact = services.extract(
            Path(state["documentPath"]),
            llm_callable=services.llm_callable,
            max_attempts=state["maxExtractionAttempts"],
            schema_path=Path(state["schemaPath"]),
            scan_semantic_consistency=services.scan_semantic_consistency,
        )
        path = Path(state["runDir"]) / "node1-extraction.json"
        return {
            "extractionArtifact": artifact,
            "extractionArtifactPath": _json_file(path, artifact),
            "status": "waiting_confirmation",
            "events": _event(
                "node1_extract",
                "completed" if artifact.get("complete") else "pending",
                pendingCount=len(artifact.get("pendingConfirmations", [])),
            ),
        }

    def confirm_node(state: AdapterWorkflowState) -> dict[str, Any]:
        artifact = state["extractionArtifact"]
        confirmed = interrupt(
            {
                "stage": "NODE_2_HUMAN_CONFIRMATION",
                "extractionArtifactPath": state["extractionArtifactPath"],
                "partialIr": artifact.get("partialIr"),
                "pendingConfirmations": artifact.get("pendingConfirmations", []),
                "consistencyFindings": artifact.get("consistencyFindings", []),
                "semanticConsistencyAudit": artifact.get(
                    "semanticConsistencyAudit", {}
                ),
            }
        )
        if not isinstance(confirmed, dict):
            raise TypeError("节点②恢复数据必须是前五组 IR JSON 对象")
        confirmed = validate_confirmed_ir(confirmed)
        path = Path(state["runDir"]) / "confirmed-ir.json"
        return {
            "confirmedIr": confirmed,
            "confirmedIrPath": _json_file(path, confirmed),
            "status": "confirmed",
            "events": _event("node2_confirm", "completed"),
        }

    def decision_node(state: AdapterWorkflowState) -> dict[str, Any]:
        result = services.decide(
            state["confirmedIr"], schema_path=Path(state["schemaPath"])
        )
        complete_path = Path(state["runDir"]) / "complete-ir.json"
        report_path = Path(state["runDir"]) / "node3-decision-report.json"
        return {
            "completeIr": result.ir,
            "completeIrPath": _json_file(complete_path, result.ir),
            "decisionReport": result.report,
            "decisionReportPath": _json_file(report_path, result.report),
            "status": "decided",
            "events": _event(
                "node3_decide",
                "completed",
                llmChoiceCount=result.report.get("llmChoiceCount", 0),
            ),
        }

    def generate_node(state: AdapterWorkflowState) -> dict[str, Any]:
        attempt = state.get("generationAttempts", 0) + 1
        project_path = Path(state["runDir"]) / "java-project"
        retry_failures = (
            state.get("failureDetails", []) if attempt > 1 else []
        )
        manifest = services.generate(
            Path(state["completeIrPath"]),
            project_path,
            Path(state["schemaPath"]),
            clean=project_path.exists() and any(project_path.iterdir()),
        )
        return {
            "generationManifest": manifest,
            "generatedProjectPath": str(project_path.resolve()),
            "generationAttempts": attempt,
            "status": "generated",
            "events": _event(
                "node4_generate",
                "completed",
                generationAttempt=attempt,
                retryFailureDetails=retry_failures,
            ),
        }

    def validate_node(state: AdapterWorkflowState) -> dict[str, Any]:
        report = services.validate(
            Path(state["completeIrPath"]),
            Path(state["generatedProjectPath"]),
            Path(state["schemaPath"]),
        )
        run_dir = Path(state["runDir"])
        attempt = state["generationAttempts"]
        attempt_path = run_dir / f"validation-report-attempt-{attempt}.json"
        final_path = run_dir / "validation-report.json"
        _json_file(attempt_path, report)
        failures = _validation_failures(report)
        return {
            "validationReport": report,
            "validationReportPath": _json_file(final_path, report),
            "validationPassed": bool(report.get("passed")),
            "failureDetails": failures,
            "status": "validated" if report.get("passed") else "retry_pending",
            "events": _event(
                "node5_validate",
                "passed" if report.get("passed") else "failed",
                generationAttempt=attempt,
                issueCount=report.get("summary", {}).get("issueCount", 0),
            ),
        }

    def success_node(state: AdapterWorkflowState) -> dict[str, Any]:
        return {
            "status": "completed",
            "events": _event("workflow", "completed"),
        }

    def failure_node(state: AdapterWorkflowState) -> dict[str, Any]:
        return {
            "status": "failed",
            "events": _event(
                "workflow",
                "failed",
                generationAttempts=state["generationAttempts"],
                failureDetails=state.get("failureDetails", []),
            ),
        }

    def validation_route(state: AdapterWorkflowState) -> str:
        if state.get("validationPassed"):
            return "success"
        if state["generationAttempts"] < state["maxGenerationAttempts"]:
            return "generate"
        return "failure"

    builder = StateGraph(AdapterWorkflowState)
    builder.add_node("normalize", normalize_node)
    builder.add_node("quality_gate", quality_gate_node)
    builder.add_node("extract", extract_node)
    builder.add_node("confirm", confirm_node)
    builder.add_node("decide", decision_node)
    builder.add_node("generate", generate_node)
    builder.add_node("validate", validate_node)
    builder.add_node("success", success_node)
    builder.add_node("failure", failure_node)
    builder.add_edge(START, "normalize")
    builder.add_edge("normalize", "quality_gate")

    def gate_route(state: AdapterWorkflowState) -> str:
        """质量门禁路由：accept → extract；reject → failure。"""
        gate = state.get("gateReport", {})
        if gate.get("action") == "reject":
            return "failure"
        return "extract"

    builder.add_conditional_edges(
        "quality_gate",
        gate_route,
        {"extract": "extract", "failure": "failure"},
    )
    builder.add_edge("extract", "confirm")
    builder.add_edge("confirm", "decide")
    builder.add_edge("decide", "generate")
    builder.add_edge("generate", "validate")
    builder.add_conditional_edges(
        "validate",
        validation_route,
        {"success": "success", "generate": "generate", "failure": "failure"},
    )
    builder.add_edge("success", END)
    builder.add_edge("failure", END)
    return builder


def _prepare_run_dir(run_dir: Path, clean: bool) -> Path:
    resolved = run_dir.resolve()
    if resolved.exists() and any(resolved.iterdir()):
        marker = resolved / RUN_MARKER
        if not clean:
            raise ValueError(
                f"运行目录非空: {resolved}; 如需重跑请使用 --clean"
            )
        if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != __version__:
            raise ValueError(f"拒绝清理无 Agent 标记的目录: {resolved}")
        for child in resolved.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    resolved.mkdir(parents=True, exist_ok=True)
    write_text(resolved / RUN_MARKER, __version__)
    return resolved


def _interrupt_payload(
    state: dict[str, Any], tasks: tuple[Any, ...] = ()
) -> dict[str, Any] | None:
    interrupts = state.get("__interrupt__", ())
    for task in tasks:
        interrupts = (*interrupts, *getattr(task, "interrupts", ()))
    for item in interrupts:
        value = getattr(item, "value", None)
        if isinstance(value, dict):
            return value
    return None


def _workflow_report(
    state: dict[str, Any], *, interrupt_payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    keys = (
        "documentPath",
        "runDir",
        "threadId",
        "status",
        "extractionArtifactPath",
        "confirmedIrPath",
        "completeIrPath",
        "decisionReportPath",
        "generatedProjectPath",
        "validationReportPath",
        "generationAttempts",
        "maxGenerationAttempts",
        "validationPassed",
        "failureDetails",
        "events",
    )
    report = {
        "workflowVersion": __version__,
        **{key: state[key] for key in keys if key in state},
    }
    if interrupt_payload is not None:
        report["interrupt"] = interrupt_payload
    return report


def _confirmed_candidate(source: Path | str) -> dict[str, Any]:
    candidate, pending = load_confirmation_artifact(source)
    if pending:
        raise ValueError(
            f"确认文件仍包含 {len(pending)} 个 pendingConfirmations"
        )
    return validate_confirmed_ir(candidate)


def workflow_session_state(session: WorkflowSession) -> dict[str, Any]:
    """Return the latest persisted values for a workflow session."""
    return dict(session.graph.get_state(session.config).values)


def start_agent_workflow_session(
    document_path: Path,
    run_dir: Path,
    *,
    max_extraction_attempts: int = 3,
    max_generation_attempts: int = 3,
    thread_id: str | None = None,
    clean: bool = False,
    services: WorkflowServices | None = None,
) -> WorkflowSession:
    """Run node 1 and pause the graph at node 2 for browser confirmation."""
    if max_extraction_attempts < 1 or max_generation_attempts < 1:
        raise ValueError("重试次数必须大于等于 1")
    services = services or WorkflowServices()
    document = document_path.resolve()
    if not document.is_file():
        raise FileNotFoundError(f"接口文档不存在: {document}")
    resolved_run_dir = _prepare_run_dir(run_dir, clean)
    resolved_thread_id = thread_id or uuid4().hex
    config = {"configurable": {"thread_id": resolved_thread_id}}
    graph = build_workflow(services).compile(checkpointer=MemorySaver())
    initial: AdapterWorkflowState = {
        "documentPath": str(document),
        "runDir": str(resolved_run_dir),
        "threadId": resolved_thread_id,
        "schemaPath": str(DEFAULT_SCHEMA.resolve()),
        "maxExtractionAttempts": max_extraction_attempts,
        "maxGenerationAttempts": max_generation_attempts,
        "generationAttempts": 0,
        "status": "started",
        "events": [],
    }
    paused = graph.invoke(initial, config=config)
    payload = _interrupt_payload(paused, graph.get_state(config).tasks)
    if payload is None:
        raise RuntimeError("工作流未在节点②按预期暂停")
    paused_report = _workflow_report(paused, interrupt_payload=payload)
    _json_file(resolved_run_dir / WORKFLOW_REPORT, paused_report)
    return WorkflowSession(graph, config, resolved_run_dir, payload)


def stream_agent_workflow_session(
    session: WorkflowSession,
    confirmed_ir: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    """Resume a paused graph and yield each node update for a web progress view."""
    confirmed = validate_confirmed_ir(confirmed_ir)
    yield from session.graph.stream(
        Command(resume=confirmed),
        config=session.config,
        stream_mode="updates",
    )
    final = workflow_session_state(session)
    _json_file(session.run_dir / WORKFLOW_REPORT, _workflow_report(final))


def resume_agent_workflow_session(
    session: WorkflowSession,
    confirmed_ir: dict[str, Any],
) -> dict[str, Any]:
    """Resume a session to completion and return its final state."""
    for _update in stream_agent_workflow_session(session, confirmed_ir):
        pass
    return workflow_session_state(session)


def run_agent_workflow(
    document_path: Path,
    run_dir: Path,
    *,
    confirmed_ir_path: Path | None = None,
    max_extraction_attempts: int = 3,
    max_generation_attempts: int = 3,
    thread_id: str | None = None,
    clean: bool = False,
    services: WorkflowServices | None = None,
    input_fn: Callable[[str], str] = input,
) -> dict[str, Any]:
    """Run through node 2, pause for a confirmed IR file, then finish."""
    session = start_agent_workflow_session(
        document_path,
        run_dir,
        max_extraction_attempts=max_extraction_attempts,
        max_generation_attempts=max_generation_attempts,
        thread_id=thread_id,
        clean=clean,
        services=services,
    )
    payload = session.interrupt_payload
    print(
        f"节点②等待人工确认: {payload['extractionArtifactPath']}",
        flush=True,
    )

    supplied = str(confirmed_ir_path.resolve()) if confirmed_ir_path else None
    while True:
        confirmation_source = supplied or input_fn(
            "请在网页导出 confirmed-ir.json，然后输入文件路径: "
        ).strip()
        try:
            confirmed = _confirmed_candidate(confirmation_source)
            break
        except (OSError, ValueError, json.JSONDecodeError) as error:
            if supplied is not None:
                raise
            print(f"确认 IR 不可用: {error}", file=sys.stderr, flush=True)

    return resume_agent_workflow_session(session, confirmed)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LangGraph 接口文档 -> IR -> Java -> 验证编排"
    )
    parser.add_argument("--document", type=Path, required=True, help="接口文档路径")
    parser.add_argument("--run-dir", type=Path, required=True, help="本次运行产物目录")
    parser.add_argument(
        "--confirmed-ir",
        type=Path,
        help="可选：已确认前五组 IR；不传时在节点②交互等待",
    )
    parser.add_argument("--max-extraction-attempts", type=int, default=3)
    parser.add_argument("--max-generation-attempts", type=int, default=3)
    parser.add_argument("--thread-id")
    parser.add_argument("--clean", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = run_agent_workflow(
            args.document,
            args.run_dir,
            confirmed_ir_path=args.confirmed_ir,
            max_extraction_attempts=args.max_extraction_attempts,
            max_generation_attempts=args.max_generation_attempts,
            thread_id=args.thread_id,
            clean=args.clean,
        )
    except (EOFError, KeyboardInterrupt):
        print("\n工作流在人工确认阶段取消", file=sys.stderr)
        return 130
    except Exception as error:  # noqa: BLE001 - CLI exposes node/provider failures
        print(f"Agent 工作流失败: {error}", file=sys.stderr)
        return 1
    validation = result.get("validationReport", {})
    summary = validation.get("summary", {})
    print(
        f"Agent 工作流{'完成' if result.get('status') == 'completed' else '失败'}: "
        f"生成 {result.get('generationAttempts', 0)} 次, "
        f"验证 {summary.get('passed', 0)}/{summary.get('total', 0)} | "
        f"{Path(args.run_dir).resolve() / WORKFLOW_REPORT}"
    )
    if result.get("status") != "completed":
        for failure in result.get("failureDetails", []):
            for issue in failure.get("issues", []):
                print(
                    f"- {failure.get('checkName', failure.get('checkId', '未知检查'))}: "
                    f"{issue.get('code', 'UNKNOWN')} | {issue.get('message', '')}",
                    file=sys.stderr,
                )
    return 0 if result.get("status") == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
