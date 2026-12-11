"""LangGraph workflow from interface document to validated Java skeleton."""

from __future__ import annotations

import argparse
import json
import logging
import operator
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from core.llm import call_chat_completion
from core.logging_setup import configure_logging, format_payload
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
GATE_SECTION_LABELS = {
    "communication": "通信方式",
    "message_format": "报文格式",
    "transaction_list": "交易清单",
    "field_table": "字段表",
}

LOGGER = logging.getLogger(__name__)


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
    validationStatus: str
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
        if check.get("status") == "failed"
        or (check.get("status") is None and not check.get("passed"))
    ]


def build_workflow(
    services: WorkflowServices | None = None,
) -> StateGraph:
    """Build nodes 0-5 and the node-5-to-node-4 bounded retry route."""
    services = services or WorkflowServices()

    def logged(
        node_name: str,
        node_fn: Callable[[AdapterWorkflowState], dict[str, Any]],
    ) -> Callable[[AdapterWorkflowState], dict[str, Any]]:
        """Record enter/exit timing and a compact result for one graph node."""

        @wraps(node_fn)
        def wrapper(state: AdapterWorkflowState) -> dict[str, Any]:
            started = time.perf_counter()
            LOGGER.info(
                "工作流节点开始 node=%s threadId=%s runDir=%s attempt=%s",
                node_name,
                state.get("threadId", "-"),
                state.get("runDir", "-"),
                state.get("generationAttempts", 0),
            )
            try:
                result = node_fn(state)
            except Exception as error:
                duration_ms = (time.perf_counter() - started) * 1000
                if type(error).__name__ in {"GraphInterrupt", "NodeInterrupt"}:
                    LOGGER.info(
                        "工作流节点暂停等待人工确认 node=%s threadId=%s durationMs=%.1f",
                        node_name,
                        state.get("threadId", "-"),
                        duration_ms,
                    )
                else:
                    LOGGER.exception(
                        "工作流节点异常 node=%s threadId=%s durationMs=%.1f",
                        node_name,
                        state.get("threadId", "-"),
                        duration_ms,
                    )
                raise
            LOGGER.info(
                "工作流节点完成 node=%s threadId=%s durationMs=%.1f status=%s events=%s",
                node_name,
                state.get("threadId", "-"),
                (time.perf_counter() - started) * 1000,
                result.get("status", "-"),
                format_payload(result.get("events", []), max_chars=1200),
            )
            return result

        return wrapper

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
        completeness = gate_dict.get("completeness", {}) if isinstance(gate_dict, dict) else {}
        return {
            "gateReport": gate_dict,
            "gateReportPath": _json_file(path, gate_dict),
            "status": "gate_passed" if gate_dict.get("action") == "accept" else "gate_rejected",
            "events": _event(
                "node0.5_quality_gate",
                gate_dict.get("action", "accept"),
                completeness=completeness.get("canProceed", True),
                missingRequired=completeness.get("missingRequired", []),
                missingOptional=completeness.get("missingOptional", []),
                reason=completeness.get("reason"),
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
            state["confirmedIr"],
            schema_path=Path(state["schemaPath"]),
            llm_callable=services.llm_callable,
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
            run_tests=True,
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
        overall_status = str(
            report.get("status") or ("passed" if report.get("passed") else "failed")
        )
        # partial 表示没有失败项、但有检查被跳过（例如未找到 Maven 无法编译），
        # 不应触发重新生成，交由前端展示“部分检查已跳过”。
        succeeded = overall_status in {"passed", "partial"}
        return {
            "validationReport": report,
            "validationReportPath": _json_file(final_path, report),
            "validationPassed": succeeded,
            "validationStatus": overall_status,
            "failureDetails": failures,
            "status": "validated" if succeeded else "retry_pending",
            "events": _event(
                "node5_validate",
                overall_status,
                generationAttempt=attempt,
                issueCount=report.get("summary", {}).get("issueCount", 0),
                skippedCount=report.get("summary", {}).get("skipped", 0),
            ),
        }

    def success_node(state: AdapterWorkflowState) -> dict[str, Any]:
        return {
            "status": "completed",
            "events": _event("workflow", "completed"),
        }

    def failure_node(state: AdapterWorkflowState) -> dict[str, Any]:
        gate_report = state.get("gateReport", {}) or {}
        completeness = (
            gate_report.get("completeness", {})
            if isinstance(gate_report, dict)
            else {}
        )
        return {
            "status": "failed",
            "events": _event(
                "workflow",
                "failed",
                generationAttempts=state["generationAttempts"],
                gateAction=(
                    gate_report.get("action") if isinstance(gate_report, dict) else None
                ),
                missingRequired=completeness.get("missingRequired", []),
                gateReason=completeness.get("reason"),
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
    builder.add_node("normalize", logged("node0_normalize", normalize_node))
    builder.add_node("quality_gate", logged("node0.5_quality_gate", quality_gate_node))
    builder.add_node("extract", logged("node1_extract", extract_node))
    builder.add_node("confirm", logged("node2_confirm", confirm_node))
    builder.add_node("decide", logged("node3_decide", decision_node))
    builder.add_node("generate", logged("node4_generate", generate_node))
    builder.add_node("validate", logged("node5_validate", validate_node))
    builder.add_node("success", logged("workflow_success", success_node))
    builder.add_node("failure", logged("workflow_failure", failure_node))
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
    LOGGER.info(
        "工作流会话启动 document=%s runDir=%s threadId=%s maxExtractionAttempts=%d "
        "maxGenerationAttempts=%d scanSemanticConsistency=%s",
        document,
        resolved_run_dir,
        resolved_thread_id,
        max_extraction_attempts,
        max_generation_attempts,
        services.scan_semantic_consistency,
    )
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
        final_state = dict(graph.get_state(config).values)
        gate_report = final_state.get("gateReport", {}) or {}
        completeness = (
            gate_report.get("completeness", {})
            if isinstance(gate_report, dict)
            else {}
        )
        gate_action = gate_report.get("action") if isinstance(gate_report, dict) else None
        missing_required = completeness.get("missingRequired", [])
        gate_reason = completeness.get("reason")
        LOGGER.error(
            "工作流未在节点②暂停 status=%s gateAction=%s missingRequired=%s "
            "reason=%s runDir=%s threadId=%s",
            final_state.get("status", "-"),
            gate_action,
            missing_required,
            gate_reason,
            resolved_run_dir,
            resolved_thread_id,
        )
        if gate_action == "reject":
            labels = [
                GATE_SECTION_LABELS.get(item, str(item)) for item in missing_required
            ]
            missing_text = "、".join(labels) if labels else "未知章节"
            raise ValueError(
                f"接口文档未通过质量门禁：缺少必填章节（{missing_text}）。"
                "请上传包含通信方式、报文格式（JSON/XML/定长/分隔符）、"
                "交易清单与字段表的接口协议原文后重试。"
            )
        raise RuntimeError("工作流未在节点②按预期暂停")
    paused_report = _workflow_report(paused, interrupt_payload=payload)
    _json_file(resolved_run_dir / WORKFLOW_REPORT, paused_report)
    LOGGER.info(
        "工作流会话已暂停等待人工确认 runDir=%s threadId=%s pendingConfirmations=%d "
        "consistencyFindings=%d",
        resolved_run_dir,
        resolved_thread_id,
        len(payload.get("pendingConfirmations", [])),
        len(payload.get("consistencyFindings", [])),
    )
    return WorkflowSession(graph, config, resolved_run_dir, payload)


def stream_agent_workflow_session(
    session: WorkflowSession,
    confirmed_ir: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    """Resume a paused graph and yield each node update for a web progress view."""
    confirmed = validate_confirmed_ir(confirmed_ir)
    thread_id = session.config.get("configurable", {}).get("thread_id", "-")
    started = time.perf_counter()
    LOGGER.info(
        "工作流恢复开始 threadId=%s runDir=%s confirmedGroups=%s",
        thread_id,
        session.run_dir,
        sorted(confirmed) if isinstance(confirmed, dict) else type(confirmed).__name__,
    )
    node_count = 0
    for update in session.graph.stream(
        Command(resume=confirmed),
        config=session.config,
        stream_mode="updates",
    ):
        node_count += 1
        LOGGER.debug(
            "工作流节点更新 threadId=%s node=%s",
            thread_id,
            next(iter(update), "") if isinstance(update, dict) else "-",
        )
        yield update
    final = workflow_session_state(session)
    _json_file(session.run_dir / WORKFLOW_REPORT, _workflow_report(final))
    LOGGER.info(
        "工作流恢复结束 threadId=%s status=%s validationPassed=%s generationAttempts=%s "
        "nodes=%d durationMs=%.1f",
        thread_id,
        final.get("status", "-"),
        bool(final.get("validationPassed")),
        final.get("generationAttempts", 0),
        node_count,
        (time.perf_counter() - started) * 1000,
    )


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
    LOGGER.info(
        "节点②等待人工确认 extractionArtifactPath=%s",
        payload.get("extractionArtifactPath", "-"),
    )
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
            LOGGER.warning("确认 IR 不可用 path=%s error=%s", confirmation_source, error)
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
    configure_logging()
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
