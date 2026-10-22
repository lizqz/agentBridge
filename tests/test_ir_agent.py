from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ir_agent.workflow import (
    WorkflowServices,
    run_agent_workflow,
    start_agent_workflow_session,
    stream_agent_workflow_session,
    workflow_session_state,
)
from ir_engine.generator import generate_project
from ir_engine.validator import validate_project
from ir_pipeline.decision import decide_complete_ir

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT_PATH = ROOT / "ir" / "example-interface-document.md"
EXTRACTION_PATH = ROOT / "generated" / "example-node1-extraction.json"


def failed_validation_report(issue: str) -> dict[str, Any]:
    return {
        "reportVersion": "1.0.0",
        "validatorVersion": "test",
        "passed": False,
        "status": "failed",
        "summary": {"total": 4, "passed": 3, "failed": 1, "issueCount": 1},
        "checks": [
            {
                "id": "compile",
                "name": "Java 编译（零警告）",
                "passed": False,
                "issues": [{"code": "TEST_FAILURE", "message": issue}],
                "details": {},
            },
            {
                "id": "business_stubs",
                "name": "业务留桩",
                "passed": True,
                "issues": [],
                "details": {},
            },
            {
                "id": "key_literals",
                "name": "密钥字面量扫描",
                "passed": True,
                "issues": [],
                "details": {},
            },
            {
                "id": "ir_landing",
                "name": "IR 落地完整性",
                "passed": True,
                "issues": [],
                "details": {},
            },
        ],
    }


@unittest.skipUnless(shutil.which("javac"), "javac is required")
class IrAgentWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="ir-agent-test-")
        self.temp_path = Path(self.temp_dir.name)
        self.artifact = json.loads(EXTRACTION_PATH.read_text(encoding="utf-8"))
        self.confirmed_path = self.temp_path / "human-confirmed.json"
        self.confirmed_path.write_text(
            json.dumps(self.artifact["partialIr"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_pause_resume_and_validation_retry_do_not_repeat_prior_nodes(self) -> None:
        calls = {"extract": 0, "decide": 0, "generate": 0, "validate": 0}
        semantic_scan_flags: list[bool] = []

        def extract(*_args: Any, **kwargs: Any) -> dict[str, Any]:
            calls["extract"] += 1
            semantic_scan_flags.append(bool(kwargs.get("scan_semantic_consistency")))
            return copy.deepcopy(self.artifact)

        def decide(*args: Any, **kwargs: Any) -> Any:
            calls["decide"] += 1
            return decide_complete_ir(*args, **kwargs)

        def generate(*args: Any, **kwargs: Any) -> dict[str, Any]:
            calls["generate"] += 1
            return generate_project(*args, **kwargs)

        def validate(*args: Any, **kwargs: Any) -> dict[str, Any]:
            calls["validate"] += 1
            if calls["validate"] == 1:
                return failed_validation_report("首次验证故意失败")
            return validate_project(*args, **kwargs)

        result = run_agent_workflow(
            DOCUMENT_PATH,
            self.temp_path / "run",
            confirmed_ir_path=self.confirmed_path,
            max_generation_attempts=3,
            services=WorkflowServices(
                extract=extract,
                decide=decide,
                generate=generate,
                validate=validate,
            ),
        )

        self.assertEqual("completed", result["status"])
        self.assertEqual(2, result["generationAttempts"])
        self.assertTrue(result["validationReport"]["passed"])
        self.assertEqual(
            {"extract": 1, "decide": 1, "generate": 2, "validate": 2}, calls
        )
        self.assertEqual([False], semantic_scan_flags)
        events = result["events"]
        self.assertEqual(1, sum(item["node"] == "node1_extract" for item in events))
        self.assertEqual(1, sum(item["node"] == "node2_confirm" for item in events))
        self.assertEqual(1, sum(item["node"] == "node3_decide" for item in events))
        self.assertEqual(2, sum(item["node"] == "node4_generate" for item in events))
        generation_events = [
            item for item in events if item["node"] == "node4_generate"
        ]
        self.assertEqual([], generation_events[0]["retryFailureDetails"])
        self.assertEqual(
            "TEST_FAILURE",
            generation_events[1]["retryFailureDetails"][0]["issues"][0]["code"],
        )
        self.assertTrue((self.temp_path / "run/validation-report-attempt-1.json").is_file())
        self.assertTrue((self.temp_path / "run/validation-report-attempt-2.json").is_file())

    def test_interactive_confirmation_prompts_then_resumes_same_graph(self) -> None:
        prompts: list[str] = []
        extract_calls = 0

        def extract(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            nonlocal extract_calls
            extract_calls += 1
            return copy.deepcopy(self.artifact)

        def provide_confirmation(prompt: str) -> str:
            prompts.append(prompt)
            return str(self.confirmed_path)

        result = run_agent_workflow(
            DOCUMENT_PATH,
            self.temp_path / "interactive-run",
            services=WorkflowServices(extract=extract),
            input_fn=provide_confirmation,
        )

        self.assertEqual("completed", result["status"])
        self.assertEqual(1, extract_calls)
        self.assertEqual(1, len(prompts))
        self.assertIn("confirmed-ir.json", prompts[0])
        self.assertEqual(
            1,
            sum(
                item["node"] == "node2_confirm"
                for item in result["events"]
            ),
        )

    def test_web_session_streams_each_resumed_node(self) -> None:
        extraction = copy.deepcopy(self.artifact)
        extraction["consistencyFindings"] = [
            {
                "findingId": "PCF_0001",
                "code": "SAMPLE_PLACEHOLDER_UNVERIFIABLE",
                "transactionCode": "TX_A",
                "direction": "request",
                "jsonPath": "$.requestSerialNo",
                "declaredValue": 32,
                "actualValue": "value",
                "sourceLocation": "TX_A request JSON 样例",
                "severity": "INFO",
                "status": "无法验证",
                "message": "占位样例无法验证",
            }
        ]
        session = start_agent_workflow_session(
            DOCUMENT_PATH,
            self.temp_path / "web-run",
            services=WorkflowServices(
                extract=lambda *_args, **_kwargs: copy.deepcopy(extraction)
            ),
        )

        self.assertEqual(
            extraction["consistencyFindings"],
            session.interrupt_payload["consistencyFindings"],
        )

        updates = list(
            stream_agent_workflow_session(session, self.artifact["partialIr"])
        )
        nodes = [next(iter(update)) for update in updates]
        final = workflow_session_state(session)

        self.assertEqual(
            ["confirm", "decide", "generate", "validate", "success"], nodes
        )
        self.assertEqual("completed", final["status"])
        self.assertTrue((self.temp_path / "web-run/workflow-report.json").is_file())

    def test_validation_stops_at_retry_limit_and_exposes_failures(self) -> None:
        calls = {"extract": 0, "decide": 0, "generate": 0, "validate": 0}

        def extract(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            calls["extract"] += 1
            return copy.deepcopy(self.artifact)

        def decide(*args: Any, **kwargs: Any) -> Any:
            calls["decide"] += 1
            return decide_complete_ir(*args, **kwargs)

        def generate(*args: Any, **kwargs: Any) -> dict[str, Any]:
            calls["generate"] += 1
            return generate_project(*args, **kwargs)

        def validate(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            calls["validate"] += 1
            return failed_validation_report(f"第 {calls['validate']} 次验证失败")

        result = run_agent_workflow(
            DOCUMENT_PATH,
            self.temp_path / "failed-run",
            confirmed_ir_path=self.confirmed_path,
            max_generation_attempts=3,
            services=WorkflowServices(
                extract=extract,
                decide=decide,
                generate=generate,
                validate=validate,
            ),
        )

        self.assertEqual("failed", result["status"])
        self.assertEqual(3, result["generationAttempts"])
        self.assertEqual(
            {"extract": 1, "decide": 1, "generate": 3, "validate": 3}, calls
        )
        self.assertEqual("TEST_FAILURE", result["failureDetails"][0]["issues"][0]["code"])
        workflow_report = json.loads(
            (self.temp_path / "failed-run/workflow-report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual("failed", workflow_report["status"])
        self.assertTrue(workflow_report["failureDetails"])


if __name__ == "__main__":
    unittest.main()
