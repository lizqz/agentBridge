from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from core.llm import LLMConfigurationError
from webapp.auth import AuthSettings, PasswordAuth, SESSION_COOKIE, hash_password
from webapp.api import (
    DEMO_ARCHIVE_SHA256,
    DEMO_SNAPSHOT_ROOT,
    AgentRecord,
    _AGENT_SESSIONS,
    _DOWNLOADS,
    _crypto_initial_values,
    _generated_files,
    _project_insights,
    create_app,
)
from webapp.integration_mode import EXTEND_TASK_MODE


ROOT = Path(__file__).resolve().parents[1]
REAL_DOCX = ROOT / "公积金冲还商业贷款接口文档(4).docx"
REAL_EXTRACTION = (
    ROOT
    / "generated"
    / "web-runs"
    / "809a67fd7ddc4a148cb11b4ca8e38699"
    / "node1-extraction.json"
)


def _fake_distillation_report(
    *,
    template: Path,
    markdown: Path | None = None,
    report_json: Path | None = None,
) -> SimpleNamespace:
    summary = SimpleNamespace(
        total_classes=2,
        layer_counts={"entry": 1},
        undetermined_classes=1,
        undetermined_ratio=0.5,
        high_confidence_classes=1,
        review_classes=1,
        review_ratio=0.5,
        display_text=lambda: "总类数：2",
    )
    return SimpleNamespace(
        project_name="demo",
        summary=summary,
        ai_interpretation="骨架解读",
        warnings=[],
        template_path=str(template),
        markdown_path=str(markdown) if markdown else None,
        json_path=str(report_json) if report_json else None,
        ai_review_rows=lambda: [["Demo", "entry", "entry", "一致", "未提供"]],
    )


def _structured_distillation_template() -> dict[str, Any]:
    return {
        "source": {"projectName": "demo"},
        "modules": [
            {
                "key": "api",
                "artifactId": "demo-api",
                "path": "demo-api",
                "role": "api",
                "dependencies": [],
                "confidenceStatus": "DETERMINISTIC",
            },
            {
                "key": "impl",
                "artifactId": "demo-impl",
                "path": "demo-impl",
                "role": "impl",
                "dependencies": [
                    {"artifactId": "demo-api"},
                    {"artifactId": "external-sdk"},
                ],
                "confidenceStatus": "DETERMINISTIC",
            },
        ],
        "layers": [
            {
                "layer": "entry",
                "moduleKeys": ["impl"],
                "packageRoots": [
                    {
                        "moduleKey": "impl",
                        "package": "com.example.entry",
                        "exemplars": ["com.example.entry.DemoController"],
                    }
                ],
                "preferredGenerationPackage": "com.example.entry",
                "confidenceStatus": "DETERMINISTIC",
            }
        ],
        "extensionPoints": [
            {
                "name": "DemoGateway",
                "layer": "entry",
                "moduleKey": "impl",
                "package": "com.example.entry",
                "contractType": "IMPLEMENT",
                "contract": "com.example.entry.DemoGateway",
                "description": "实现该接口以增加一种接入方式。",
                "confidenceStatus": "HIGH_CONFIDENCE",
            }
        ],
        "readiness": {
            "status": "NEEDS_CONFIRMATION",
            "reasons": ["需要确认生成包。"],
            "requiredConfirmations": ["$.layers.entry"],
        },
        "unresolved": [
            {
                "id": "entry-package",
                "fieldPath": "$.layers.entry.preferredGenerationPackage",
                "description": "需要确认接入层代码包。",
                "candidates": ["com.example.entry"],
            }
        ],
    }


class ReactApiTests(unittest.TestCase):
    def setUp(self) -> None:
        _AGENT_SESSIONS.clear()
        _DOWNLOADS.clear()
        self.temporary = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temporary.name)
        self.database_path = self.temp_path / "agentbridge.sqlite3"
        self.cache_path = self.temp_path / "distiller-cache"
        self.client = TestClient(
            create_app(
                task_database=self.database_path,
                distiller_cache_root=self.cache_path,
                load_auth_from_environment=False,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.temporary.cleanup()

    def test_app_startup_rejects_missing_llm_configuration(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("webapp.api.load_project_env"),
            patch("core.llm.load_project_env"),
            self.assertRaisesRegex(
                LLMConfigurationError, "LLM_API_KEY 或 DEEPSEEK_API_KEY"
            ),
        ):
            with TestClient(
                create_app(
                    task_database=self.temp_path / "missing-llm.sqlite3",
                    distiller_cache_root=self.temp_path / "missing-llm-cache",
                )
            ):
                pass

    def _start_entry_confirmation_session(
        self, *, real_document: bool = False
    ) -> dict[str, Any]:
        if real_document:
            artifact = json.loads(REAL_EXTRACTION.read_text(encoding="utf-8"))
            filename = REAL_DOCX.name
            content = REAL_DOCX.read_bytes()
            media_type = (
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document"
            )
        else:
            partial_ir = json.loads(
                (ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8")
            )
            partial_ir.pop("generationDecisions")
            partial_ir["transactions"][0].pop("entryType")
            partial_ir["transactions"].append(
                {
                    "transactionCode": "TX_B",
                    "transactionName": "已确认入口的交易",
                    "entryType": "HTTP",
                }
            )
            artifact = {
                "partialIr": partial_ir,
                "pendingConfirmations": [
                    {
                        "path": "$.transactions",
                        "taskId": "transactions",
                        "status": "待人工确认",
                        "reason": "文档未明确 HTTP 或 SOCKET 入口类型",
                        "attempts": 0,
                    },
                    {
                        "path": "$.cryptography",
                        "taskId": "cryptography",
                        "status": "待人工确认",
                        "reason": "需要继续核对加密配置",
                        "attempts": 0,
                    },
                ],
                "consistencyFindings": [],
            }
            filename = "interface.md"
            content = b"# Interface\nThe connection uses a private network."
            media_type = "text/markdown"

        class Session:
            interrupt_payload = copy.deepcopy(artifact)

        with (
            patch("webapp.api.load_project_env"),
            patch("webapp.api.start_agent_workflow_session", return_value=Session()),
        ):
            response = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={"document": (filename, content, media_type)},
            )

        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def test_agent_session_release_is_idempotent(self) -> None:
        started = self._start_entry_confirmation_session()
        session_id = started["sessionId"]
        self.assertIn(session_id, _AGENT_SESSIONS)

        first = self.client.delete(f"/api/agent/{session_id}")
        second = self.client.delete(f"/api/agent/{session_id}")
        unknown = self.client.delete("/api/agent/unknown-session")

        self.assertEqual(
            {"sessionId": session_id, "released": True, "alreadyReleased": False},
            first.json(),
        )
        self.assertEqual(200, first.status_code)
        self.assertEqual(
            {"sessionId": session_id, "released": False, "alreadyReleased": True},
            second.json(),
        )
        self.assertEqual(200, second.status_code)
        self.assertEqual(
            {
                "sessionId": "unknown-session",
                "released": False,
                "alreadyReleased": True,
            },
            unknown.json(),
        )
        self.assertEqual(200, unknown.status_code)
        self.assertNotIn(session_id, _AGENT_SESSIONS)

    def _start_mixed_communication_session(
        self,
        *,
        document_text: str = "# mixed",
        message_format: str = "JSON",
        http_routing_strategy: str = "METHOD_LEVEL",
    ) -> dict[str, Any]:
        partial_ir = json.loads(
            (ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8")
        )
        partial_ir.pop("generationDecisions")
        transaction_templates = (
            ("HTTP_A", "HTTP 查询甲", "HTTP"),
            ("HTTP_B", "HTTP 查询乙", "HTTP"),
            ("SOCKET_C", "Socket 查询丙", "SOCKET"),
        )
        partial_ir["transactions"] = [
            {
                "transactionCode": code,
                "transactionName": name,
                "entryType": entry_type,
            }
            for code, name, entry_type in transaction_templates
        ]
        field_template = partial_ir["fieldTables"][0]
        partial_ir["fieldTables"] = [
            {**copy.deepcopy(field_template), "transactionCode": code}
            for code, _name, _entry_type in transaction_templates
        ]
        for code_table in partial_ir["codeTables"]:
            code_table["transactionCodes"] = [
                code for code, _name, _entry_type in transaction_templates
            ]
        policy_template = partial_ir["cryptography"]["policies"][0]
        partial_ir["cryptography"]["policies"] = [
            {**copy.deepcopy(policy_template), "transactionCode": code}
            for code, _name, _entry_type in transaction_templates
        ]
        partial_ir["communications"] = [
            {
                "communicationId": "SHARED_HTTP",
                "transactionCodes": ["HTTP_A", "HTTP_B"],
                "entryType": "HTTP",
                "messageFormat": message_format,
                "characterEncoding": "UTF-8",
                "routingStrategy": http_routing_strategy,
                "http": {
                    "method": "POST",
                    "endpointPath": "/legacy/shared",
                    "contentType": "application/xml"
                    if message_format == "XML"
                    else "application/json",
                },
            },
            {
                "communicationId": "SOCKET_EXISTING",
                "transactionCodes": ["SOCKET_C"],
                "entryType": "SOCKET",
                "messageFormat": message_format,
                "characterEncoding": "UTF-8",
                "routingStrategy": "TRANSACTION_CODE",
                "socket": {
                    "framing": "LENGTH_PREFIXED",
                    "transactionCodeField": "JYDM",
                    "lengthHeaderBytes": 4,
                },
            },
        ]
        artifact = {
            "partialIr": partial_ir,
            "pendingConfirmations": [
                {
                    "path": "$.communications",
                    "taskId": "communications",
                    "status": "待人工确认",
                    "reason": "需要人工确认每笔交易的通讯配置",
                    "attempts": 0,
                }
            ],
            "consistencyFindings": [],
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)

        with (
            patch("webapp.api.load_project_env"),
            patch("webapp.api.start_agent_workflow_session", return_value=Session()),
        ):
            response = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={
                    "document": (
                        "mixed.md",
                        document_text.encode("utf-8"),
                        "text/markdown",
                    )
                },
            )
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def test_health_exposes_frontend_contract(self) -> None:
        response = self.client.get("/api/health")

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("ok", payload["status"])
        self.assertEqual(2, len(payload["taskModes"]))
        self.assertEqual(
            ["transactions", "fieldTables", "codeTables", "cryptography", "communications"],
            payload["confirmationGroups"],
        )

    def test_crypto_initial_values_reuse_existing_concrete_references(self) -> None:
        partial_ir = json.loads(
            (ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8")
        )

        values = _crypto_initial_values(partial_ir)

        self.assertFalse(values["useDeploymentPlaceholders"])
        self.assertEqual("CONFIG_ITEM", values["globalReferenceType"])
        self.assertEqual(
            "adapter.crypto.global-enabled", values["globalReferenceName"]
        )
        self.assertEqual("CONFIG_ITEM", values["keyReferenceType"])
        self.assertEqual(
            "adapter.region.crypto.peer-public-key", values["peerPublicKeyName"]
        )
        self.assertEqual(
            "adapter.region.crypto.self-private-key", values["selfPrivateKeyName"]
        )

        partial_ir["cryptography"]["globalSwitchReference"] = None
        for policy in partial_ir["cryptography"]["policies"]:
            policy.pop("enabledReference", None)
            for key_reference in policy.get("keyReferences", []):
                key_reference.pop("reference", None)
        placeholder_values = _crypto_initial_values(partial_ir)
        self.assertTrue(placeholder_values["useDeploymentPlaceholders"])

    def test_tracked_demo_snapshot_matches_canonical_archive_digest(self) -> None:
        template = json.loads(
            (DEMO_SNAPSHOT_ROOT / "skeleton-template.v1.json").read_text(
                encoding="utf-8"
            )
        )
        report_path = DEMO_SNAPSHOT_ROOT / "project-distillation-report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))

        self.assertEqual(
            DEMO_ARCHIVE_SHA256,
            template["source"]["archiveSha256"],
        )
        self.assertEqual(
            template["source"]["distillationReportSha256"],
            hashlib.sha256(report_path.read_bytes()).hexdigest(),
        )
        self.assertEqual(71, len(report["classes"]))

    def test_password_authentication_protects_all_business_apis(self) -> None:
        auth = PasswordAuth(
            AuthSettings(
                password_hash=hash_password(
                    "test-access-password",
                    salt=b"fixed-test-salt!",
                    iterations=100_000,
                ),
                session_secret=b"test-session-secret-with-at-least-32-bytes",
            )
        )
        protected_client = TestClient(
            create_app(
                task_database=self.temp_path / "protected.sqlite3",
                password_auth=auth,
                load_auth_from_environment=False,
            )
        )
        try:
            status = protected_client.get("/api/auth/status")
            rejected_health = protected_client.get("/api/health")
            rejected_tasks = protected_client.get("/api/tasks")
            rejected_docs = protected_client.get("/api/openapi.json")
            wrong_password = protected_client.post(
                "/api/auth/login",
                json={"password": "wrong-password"},
            )
            login = protected_client.post(
                "/api/auth/login",
                json={"password": "test-access-password"},
            )
            accepted_health = protected_client.get("/api/health")
            authenticated_status = protected_client.get("/api/auth/status")
            logout = protected_client.post("/api/auth/logout")
            rejected_after_logout = protected_client.get("/api/tasks")
        finally:
            protected_client.close()

        self.assertEqual(
            {"required": True, "authenticated": False},
            status.json(),
        )
        self.assertEqual(401, rejected_health.status_code)
        self.assertEqual("DENY", rejected_health.headers["x-frame-options"])
        self.assertEqual("nosniff", rejected_health.headers["x-content-type-options"])
        self.assertEqual(401, rejected_tasks.status_code)
        self.assertEqual(401, rejected_docs.status_code)
        self.assertEqual(401, wrong_password.status_code)
        self.assertEqual("访问密码不正确", wrong_password.json()["detail"]["message"])
        self.assertEqual(200, login.status_code)
        self.assertIn(SESSION_COOKIE, login.cookies)
        self.assertIn("HttpOnly", login.headers["set-cookie"])
        self.assertIn("SameSite=strict", login.headers["set-cookie"])
        self.assertEqual(200, accepted_health.status_code)
        self.assertEqual(
            {"required": True, "authenticated": True},
            authenticated_status.json(),
        )
        self.assertEqual(200, logout.status_code)
        self.assertEqual(401, rejected_after_logout.status_code)

    def test_distiller_endpoint_reuses_existing_analyzer(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            template = temp_path / "skeleton-template.v1.json"
            template.write_text("{}", encoding="utf-8")

            class Summary:
                total_classes = 2
                layer_counts = {"entry": 1}
                undetermined_classes = 1
                undetermined_ratio = 0.5
                high_confidence_classes = 1
                review_classes = 1
                review_ratio = 0.5

                @staticmethod
                def display_text() -> str:
                    return "总类数：2"

            class Report:
                project_name = "demo"
                summary = Summary()
                ai_interpretation = "骨架解读"
                warnings: list[str] = []
                template_path = str(template)
                markdown_path = None
                json_path = None

                @staticmethod
                def ai_review_rows() -> list[list[str]]:
                    return [["Demo", "entry", "entry", "一致", "未提供"]]

            with patch("webapp.api.analyze_project_archive", return_value=Report()):
                response = self.client.post(
                    "/api/distiller/analyze",
                    files={"archive": ("demo.zip", b"zip", "application/zip")},
                )

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("demo", payload["projectName"])
        self.assertEqual(2, payload["summary"]["totalClasses"])
        self.assertFalse(payload["cached"])
        self.assertTrue(payload["downloads"]["template"].startswith("/api/downloads/"))
        self.assertEqual(
            {
                "status": "UNDETERMINED",
                "summary": "无法判断",
                "evidence": [],
            },
            payload["projectInsights"]["purpose"],
        )
        self.assertEqual(
            "无法判断",
            payload["projectInsights"]["extractableSkeleton"]["summary"],
        )
        self.assertEqual([], payload["projectInsights"]["architecture"]["nodes"])
        self.assertEqual([], payload["projectInsights"]["architecture"]["relations"])

    def test_distiller_insights_use_template_evidence_and_match_cache_replay(
        self,
    ) -> None:
        template = self.temp_path / "skeleton-template.v1.json"
        template.write_text(
            json.dumps(_structured_distillation_template(), ensure_ascii=False),
            encoding="utf-8",
        )
        report = _fake_distillation_report(template=template)

        with patch("webapp.api.analyze_project_archive", return_value=report) as analyzer:
            live = self.client.post(
                "/api/distiller/analyze",
                files={"archive": ("demo.zip", b"insight project", "application/zip")},
            )
            cache_manifest = (
                self.cache_path / live.json()["archiveSha256"] / "manifest.json"
            )
            old_manifest = json.loads(cache_manifest.read_text(encoding="utf-8"))
            old_manifest["payload"].pop("projectInsights")
            cache_manifest.write_text(
                json.dumps(old_manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            restarted_client = TestClient(
                create_app(
                    task_database=self.database_path,
                    distiller_cache_root=self.cache_path,
                    load_auth_from_environment=False,
                )
            )
            try:
                replay = restarted_client.post(
                    "/api/distiller/analyze",
                    files={
                        "archive": (
                            "renamed.zip",
                            b"insight project",
                            "application/zip",
                        )
                    },
                )
            finally:
                restarted_client.close()

        self.assertEqual(200, live.status_code, live.text)
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual(1, analyzer.call_count)
        self.assertFalse(live.json()["cached"])
        self.assertTrue(replay.json()["cached"])
        insights = live.json()["projectInsights"]
        self.assertEqual(insights, replay.json()["projectInsights"])
        self.assertEqual("PARTIAL", insights["purpose"]["status"])
        self.assertIn("具体业务用途无法判断", insights["purpose"]["summary"])
        self.assertEqual("PARTIAL", insights["extractableSkeleton"]["status"])
        self.assertEqual(
            ["api", "impl"],
            [item["key"] for item in insights["extractableSkeleton"]["modules"]],
        )
        self.assertEqual(
            ["CLASSIFICATION", "TEMPLATE"],
            sorted({item["evidenceType"] for item in insights["extractionReasons"]}),
        )
        self.assertEqual(
            {"MODULE", "LAYER", "EXTENSION_POINT"},
            {item["type"] for item in insights["architecture"]["nodes"]},
        )
        relations = insights["architecture"]["relations"]
        self.assertEqual(
            {"DEPENDS_ON", "LOCATED_IN", "BELONGS_TO_LAYER", "DEFINED_IN"},
            {item["type"] for item in relations},
        )
        self.assertTrue(all(item["evidence"] for item in relations))
        self.assertFalse(
            any("external-sdk" in json.dumps(item) for item in relations),
            "未映射到内部模块的依赖不能被推断成架构关系",
        )

    def test_distiller_insights_degrade_for_malformed_template(self) -> None:
        insights = _project_insights(
            {
                "projectName": "broken",
                "summary": {"totalClasses": 0},
                "rows": [],
            },
            {
                "modules": {"key": "not-a-list"},
                "layers": "not-a-list",
                "extensionPoints": [{"name": 123}],
                "readiness": {"status": "READY"},
                "unresolved": None,
            },
        )

        self.assertEqual("UNDETERMINED", insights["purpose"]["status"])
        self.assertEqual("无法判断", insights["purpose"]["summary"])
        self.assertEqual(
            "UNDETERMINED", insights["extractableSkeleton"]["status"]
        )
        self.assertEqual(
            "无法判断", insights["extractableSkeleton"]["summary"]
        )
        self.assertEqual([], insights["architecture"]["nodes"])
        self.assertEqual([], insights["architecture"]["relations"])

    def test_distiller_cache_survives_app_restart_and_keeps_downloads(self) -> None:
        template = self.temp_path / "skeleton-template.v1.json"
        markdown = self.temp_path / "project-distillation-report.md"
        report_json = self.temp_path / "project-distillation-report.json"
        template.write_text("{}", encoding="utf-8")
        markdown.write_text("# report", encoding="utf-8")
        report_json.write_text('{"ok":true}', encoding="utf-8")
        report = _fake_distillation_report(
            template=template,
            markdown=markdown,
            report_json=report_json,
        )

        with patch("webapp.api.analyze_project_archive", return_value=report) as analyzer:
            first = self.client.post(
                "/api/distiller/analyze",
                files={"archive": ("demo.zip", b"same zip bytes", "application/zip")},
            )
            restarted_client = TestClient(
                create_app(
                    task_database=self.database_path,
                    distiller_cache_root=self.cache_path,
                    load_auth_from_environment=False,
                )
            )
            try:
                second = restarted_client.post(
                    "/api/distiller/analyze",
                    files={
                        "archive": (
                            "renamed.zip",
                            b"same zip bytes",
                            "application/zip",
                        )
                    },
                )
                downloaded = restarted_client.get(
                    second.json()["downloads"]["markdown"]
                )
            finally:
                restarted_client.close()

        self.assertEqual(200, first.status_code)
        self.assertEqual(200, second.status_code)
        self.assertFalse(first.json()["cached"])
        self.assertTrue(second.json()["cached"])
        self.assertEqual(
            first.json()["archiveSha256"], second.json()["archiveSha256"]
        )
        self.assertEqual(1, analyzer.call_count)
        self.assertEqual(200, downloaded.status_code)
        self.assertEqual("# report", downloaded.text)

    def test_integration_cache_creates_a_fresh_context_for_every_upload(self) -> None:
        template = self.temp_path / "skeleton-template.v1.json"
        template.write_text("{}", encoding="utf-8")
        report = _fake_distillation_report(template=template)
        context_ids = iter(("context-first", "context-second"))

        def register(*_args, **_kwargs):
            context_id = next(context_ids)
            return context_id, "骨架理解完成", "解读", [["role"]], str(template)

        with (
            patch("webapp.api.analyze_project_archive", return_value=report) as analyzer,
            patch(
                "webapp.api.register_cached_integration_archive",
                side_effect=register,
            ) as registrar,
        ):
            first = self.client.post(
                "/api/integration/analyze",
                files={"archive": ("demo.zip", b"same project", "application/zip")},
            )
            second = self.client.post(
                "/api/integration/analyze",
                files={"archive": ("demo.zip", b"same project", "application/zip")},
            )

        self.assertEqual(200, first.status_code)
        self.assertEqual(200, second.status_code)
        self.assertEqual("context-first", first.json()["contextId"])
        self.assertEqual("context-second", second.json()["contextId"])
        self.assertFalse(first.json()["cached"])
        self.assertTrue(second.json()["cached"])
        self.assertEqual(1, analyzer.call_count)
        self.assertEqual(2, registrar.call_count)

    def test_cached_job_replays_timeline_before_returning_fixed_result(self) -> None:
        template = self.temp_path / "skeleton-template.v1.json"
        template.write_text("{}", encoding="utf-8")
        report = _fake_distillation_report(template=template)

        with patch("webapp.api.analyze_project_archive", return_value=report) as analyzer:
            primed = self.client.post(
                "/api/distiller/analyze",
                files={"archive": ("demo.zip", b"cached demo", "application/zip")},
            )
            replay_client = TestClient(
                create_app(
                    task_database=self.database_path,
                    distiller_cache_root=self.cache_path,
                    demo_replay_seconds=0.05,
                    load_auth_from_environment=False,
                )
            )
            try:
                started = replay_client.post(
                    "/api/distiller/jobs",
                    files={"archive": ("demo.zip", b"cached demo", "application/zip")},
                )
                initial = started.json()
                time.sleep(0.07)
                completed = replay_client.get(
                    f"/api/analysis-jobs/{initial['jobId']}"
                )
            finally:
                replay_client.close()

        self.assertEqual(200, primed.status_code)
        self.assertEqual(202, started.status_code)
        self.assertTrue(initial["cached"])
        self.assertTrue(initial["replay"])
        self.assertEqual("running", initial["status"])
        self.assertIsNone(initial["result"])
        self.assertEqual(1, initial["events"][0]["seq"])
        self.assertEqual(200, completed.status_code)
        final = completed.json()
        self.assertEqual("complete", final["status"])
        self.assertEqual(1.0, final["progress"])
        self.assertEqual("demo", final["result"]["projectName"])
        self.assertGreaterEqual(len(final["events"]), 9)
        event_messages = "\n".join(event["message"] for event in final["events"])
        self.assertIn("正在建立源码结构索引", event_messages)
        self.assertIn("正在交叉核验 AI 判断与规则证据", event_messages)
        self.assertNotIn("固定分析回放", event_messages)
        self.assertNotIn("快照", event_messages)
        self.assertNotIn(
            "正在 AI 分析",
            event_messages,
        )
        self.assertEqual(1, analyzer.call_count)

    def test_uncached_job_reports_real_progress_and_persists_result(self) -> None:
        template = self.temp_path / "skeleton-template.v1.json"
        template.write_text("{}", encoding="utf-8")
        report = _fake_distillation_report(template=template)

        def analyze(*_args, **kwargs):
            callback = kwargs["progress_callback"]
            callback(0.1, "正在提取文件级依赖图")
            callback(0.85, "正在交叉核验")
            return report

        with patch("webapp.api.analyze_project_archive", side_effect=analyze) as analyzer:
            started = self.client.post(
                "/api/distiller/jobs",
                files={"archive": ("new.zip", b"uncached demo", "application/zip")},
            )
            job_id = started.json()["jobId"]
            final = None
            for _attempt in range(100):
                polled = self.client.get(f"/api/analysis-jobs/{job_id}")
                if polled.json()["status"] in {"complete", "error"}:
                    final = polled.json()
                    break
                time.sleep(0.01)

        self.assertEqual(202, started.status_code)
        self.assertIsNotNone(final)
        self.assertEqual("complete", final["status"])
        self.assertFalse(final["cached"])
        self.assertEqual("demo", final["result"]["projectName"])
        self.assertEqual(
            [1, 2, 3],
            [event["seq"] for event in final["events"]],
        )
        self.assertEqual(1, analyzer.call_count)
        self.assertIsNotNone(
            self.client.get("/api/analysis-jobs/missing").json()["detail"]
        )

    def test_duplicate_upload_reuses_running_job(self) -> None:
        template = self.temp_path / "skeleton-template.v1.json"
        template.write_text("{}", encoding="utf-8")
        report = _fake_distillation_report(template=template)
        analysis_started = threading.Event()
        release_analysis = threading.Event()

        def analyze(*_args, **_kwargs):
            analysis_started.set()
            release_analysis.wait(5)
            return report

        with patch("webapp.api.analyze_project_archive", side_effect=analyze) as analyzer:
            first = self.client.post(
                "/api/distiller/jobs",
                files={"archive": ("demo.zip", b"same archive", "application/zip")},
            )
            self.assertEqual(202, first.status_code)
            self.assertTrue(analysis_started.wait(5))
            second = self.client.post(
                "/api/distiller/jobs",
                files={"archive": ("demo.zip", b"same archive", "application/zip")},
            )
            release_analysis.set()
            job_id = first.json()["jobId"]
            final = None
            for _attempt in range(100):
                polled = self.client.get(f"/api/analysis-jobs/{job_id}")
                if polled.json()["status"] in {"complete", "error"}:
                    final = polled.json()
                    break
                time.sleep(0.01)

        self.assertEqual(202, second.status_code)
        self.assertEqual(job_id, second.json()["jobId"])
        self.assertIsNotNone(final)
        self.assertEqual("complete", final["status"])
        self.assertEqual(1, analyzer.call_count)

    def test_matching_demo_snapshot_seeds_first_upload_without_analysis(self) -> None:
        archive_bytes = b"canonical demo archive"
        archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
        snapshot = self.temp_path / "snapshot"
        snapshot.mkdir()
        report_path = snapshot / "project-distillation-report.json"
        report_path.write_text(
            json.dumps(
                {
                    "schema_version": "2.0",
                    "project_name": "seeded-demo",
                    "summary": {
                        "total_classes": 1,
                        "layer_counts": {"entry": 1},
                        "undetermined_classes": 0,
                        "undetermined_ratio": 0.0,
                        "high_confidence_classes": 1,
                        "review_classes": 0,
                        "review_ratio": 0.0,
                    },
                    "classes": [
                        {
                            "class_name": "DemoController",
                            "layer": "entry",
                            "rationale": "Controller",
                            "ai_layer": "entry",
                            "ai_rationale": "HTTP 入口",
                            "verification_status": "高置信度",
                            "human_annotation": "未提供",
                        }
                    ],
                    "ai_interpretation": "已验证的固定解读",
                    "warnings": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        report_sha256 = hashlib.sha256(report_path.read_bytes()).hexdigest()
        (snapshot / "project-distillation-report.md").write_text(
            "# seeded report", encoding="utf-8"
        )
        (snapshot / "skeleton-template.v1.json").write_text(
            json.dumps(
                {
                    "source": {
                        "archiveSha256": archive_sha256,
                        "distillationReportSha256": report_sha256,
                    }
                }
            ),
            encoding="utf-8",
        )
        seeded_client = TestClient(
            create_app(
                task_database=self.database_path,
                distiller_cache_root=self.temp_path / "seeded-cache",
                demo_replay_seconds=0,
                demo_snapshot_root=snapshot,
                demo_archive_sha256=archive_sha256,
                load_auth_from_environment=False,
            )
        )
        try:
            with patch("webapp.api.analyze_project_archive") as analyzer:
                first = seeded_client.post(
                    "/api/distiller/analyze",
                    files={"archive": ("demo.zip", archive_bytes, "application/zip")},
                )
                job = seeded_client.post(
                    "/api/distiller/jobs",
                    files={"archive": ("demo.zip", archive_bytes, "application/zip")},
                )
        finally:
            seeded_client.close()

        self.assertEqual(200, first.status_code)
        self.assertTrue(first.json()["cached"])
        self.assertEqual("seeded-demo", first.json()["projectName"])
        self.assertEqual(202, job.status_code)
        self.assertTrue(job.json()["replay"])
        self.assertEqual("complete", job.json()["status"])
        analyzer.assert_not_called()

    def test_group_update_rejects_unknown_session(self) -> None:
        response = self.client.put(
            "/api/agent/missing/groups/transactions",
            json={"value": []},
        )

        self.assertEqual(404, response.status_code)
        self.assertIn("会话已失效", response.json()["detail"]["message"])

    def test_real_document_exposes_guided_items_and_grounded_entry_evidence(
        self,
    ) -> None:
        payload = self._start_entry_confirmation_session(real_document=True)

        self.assertFalse(payload["canContinue"])
        items = {item["id"]: item for item in payload["confirmationItems"]}
        self.assertEqual(
            {
                "transactions.entryType",
                "cryptography.review",
                "communications.review",
                "crossGroupValidation",
            },
            set(items),
        )

        entry = items["transactions.entryType"]
        self.assertEqual("入口交易清单", entry["moduleLabel"])
        self.assertTrue(entry["required"])
        self.assertFalse(entry["automatic"])
        self.assertEqual(
            ["HTTP", "SOCKET"],
            [option["value"] for option in entry["options"]],
        )
        self.assertEqual(4, len(entry["affectedLabels"]))
        evidence = entry["evidence"]
        self.assertTrue(evidence["found"])
        self.assertEqual("DOCX 段落 66", evidence["location"])
        self.assertEqual(
            "本接口的网络采用浙江省直中心与商业银行的原有专线网络。",
            evidence["quote"],
        )
        self.assertNotEqual(entry["reason"], evidence["quote"])

        crypto = items["cryptography.review"]
        self.assertEqual("加解密配置", crypto["moduleLabel"])
        self.assertIn("密钥引用", crypto["question"])
        self.assertEqual([], crypto["options"])
        self.assertTrue(crypto["reason"])
        self.assertTrue(crypto["evidence"]["excerpts"])
        self.assertIn(
            "SM4Utils.encryptEcb",
            crypto["evidence"]["excerpts"][0]["quote"],
        )
        self.assertNotIn(
            crypto["reason"],
            [excerpt["quote"] for excerpt in crypto["evidence"]["excerpts"]],
        )
        crypto_fields = {field["key"]: field for field in crypto["fields"]}
        self.assertEqual("radio", crypto_fields["schemeId"]["control"])
        self.assertEqual(
            "radio", crypto_fields["useDeploymentPlaceholders"]["control"]
        )
        self.assertEqual(
            {"schemeId": ["ENVELOPE_SM2_SM4"]},
            crypto_fields["mode"]["visibleWhen"],
        )
        for field_key in (
            "globalReferenceName",
            "enabledReferenceName",
            "peerPublicKeyName",
            "selfPrivateKeyName",
            "staticSymmetricKeyName",
        ):
            self.assertTrue(crypto_fields[field_key]["required"])
        self.assertEqual(
            [
                "密钥用途与密钥引用不是同一件事",
                "PEER_PUBLIC_KEY 与 SELF_PRIVATE_KEY",
                "STATIC_SYMMETRIC_KEY",
            ],
            [section["title"] for section in crypto["helpSections"]],
        )
        self.assertTrue(
            all(section["description"] for section in crypto["helpSections"])
        )
        self.assertNotIn("body", crypto["helpSections"][0])

        communication = items["communications.review"]
        self.assertTrue(communication["reason"])
        self.assertTrue(communication["blocked"])
        self.assertTrue(communication["evidence"]["excerpts"])
        self.assertEqual(
            "DOCX 段落 66",
            communication["evidence"]["excerpts"][0]["location"],
        )
        self.assertNotIn(
            communication["reason"],
            [
                excerpt["quote"]
                for excerpt in communication["evidence"]["excerpts"]
            ],
        )

        automatic = items["crossGroupValidation"]
        self.assertTrue(automatic["automatic"])
        self.assertFalse(automatic["required"])
        self.assertEqual([], automatic["options"])

    def test_entry_preview_is_read_only_and_commit_updates_only_missing_entries(
        self,
    ) -> None:
        started = self._start_entry_confirmation_session()
        session_id = started["sessionId"]
        record = _AGENT_SESSIONS[session_id]
        before_ir = copy.deepcopy(record.partial_ir)
        before_pending = copy.deepcopy(record.pending)

        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/preview",
            json={"value": "SOCKET"},
        )

        self.assertEqual(200, preview.status_code, preview.text)
        preview_payload = preview.json()
        self.assertEqual("draft", preview_payload["status"])
        self.assertIn("确认后才会真正写入 IR", preview_payload["summary"])
        self.assertEqual(["TX_A"], preview_payload["draft"]["values"]["selectedTransactions"])
        self.assertEqual("SOCKET", preview_payload["draft"]["values"]["entryType"])
        self.assertEqual(before_ir, record.partial_ir)
        self.assertEqual(before_pending, record.pending)

        committed = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/commit",
            json={"draft": preview_payload["draft"]},
        )

        self.assertEqual(200, committed.status_code, committed.text)
        committed_payload = committed.json()
        transactions = {
            item["transactionCode"]: item
            for item in committed_payload["partialIr"]["transactions"]
        }
        self.assertEqual("SOCKET", transactions["TX_A"]["entryType"])
        self.assertEqual("HTTP", transactions["TX_B"]["entryType"])
        self.assertFalse(committed_payload["canContinue"])
        self.assertNotIn(
            "transactions.entryType",
            [item["id"] for item in committed_payload["confirmationItems"]],
        )
        self.assertIn(
            "cryptography.review",
            [item["id"] for item in committed_payload["confirmationItems"]],
        )
        remaining_tasks = {
            item["taskId"] for item in committed_payload["pendingConfirmations"]
        }
        self.assertNotIn("transactions", remaining_tasks)
        self.assertIn("cryptography", remaining_tasks)
        self.assertIn("crossGroupValidation", remaining_tasks)

        edited_transactions = copy.deepcopy(committed_payload["partialIr"]["transactions"])
        edited_transactions[1]["transactionName"] = "已确认后允许普通编辑"
        regular_edit = self.client.put(
            f"/api/agent/{session_id}/groups/transactions",
            json={"value": edited_transactions},
        )
        self.assertEqual(200, regular_edit.status_code, regular_edit.text)

    def test_entry_confirmation_rejects_tampered_or_stale_drafts(self) -> None:
        started = self._start_entry_confirmation_session()
        session_id = started["sessionId"]
        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/preview",
            json={"value": "HTTP"},
        ).json()
        record = _AGENT_SESSIONS[session_id]

        tampered = copy.deepcopy(preview["draft"])
        tampered["values"]["entryType"] = "SOCKET"
        rejected = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/commit",
            json={"draft": tampered},
        )
        self.assertEqual(422, rejected.status_code)
        self.assertIn("最近一次预览", rejected.json()["detail"]["message"])
        self.assertNotIn("entryType", record.partial_ir["transactions"][0])

        record.pending[0]["reason"] = "待确认状态已变化"
        stale = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/commit",
            json={"draft": preview["draft"]},
        )
        self.assertEqual(422, stale.status_code)
        self.assertIn("预览已经过期", stale.json()["detail"]["message"])
        self.assertNotIn("entryType", record.partial_ir["transactions"][0])

    def test_communication_confirmation_applies_selected_transactions_in_batches(
        self,
    ) -> None:
        started = self._start_mixed_communication_session()
        session_id = started["sessionId"]
        record = _AGENT_SESSIONS[session_id]
        communication = {
            item["id"]: item for item in started["confirmationItems"]
        }["communications.review"]
        scope_field = next(
            field
            for field in communication["fields"]
            if field["key"] == "selectedTransactions"
        )

        self.assertEqual("checkbox-list", scope_field["control"])
        self.assertFalse(scope_field["readonly"])
        self.assertEqual(
            ["HTTP_A", "HTTP_B"],
            [option["value"] for option in scope_field["options"]],
        )
        self.assertEqual(
            {
                "entryType": "HTTP",
                "transactionCodes": ["HTTP_A", "HTTP_B"],
                "remainingCount": 3,
            },
            communication["batch"],
        )
        message_format_field = next(
            field
            for field in communication["fields"]
            if field["key"] == "messageFormat"
        )
        self.assertEqual("select", message_format_field["control"])
        self.assertFalse(message_format_field["readonly"])
        self.assertEqual(
            "/legacy/shared/{transactionCode}",
            communication["initialValues"]["endpointTemplate"],
        )

        invalid_scopes = (
            ([], "至少选择"),
            (["UNKNOWN"], "未知交易"),
            (["HTTP_A", "SOCKET_C"], "同一通讯入口类型"),
            (["SOCKET_C"], "不属于当前待确认批次"),
        )
        for selected, expected_message in invalid_scopes:
            with self.subTest(selected=selected):
                values = copy.deepcopy(communication["initialValues"])
                values["selectedTransactions"] = selected
                rejected = self.client.post(
                    f"/api/agent/{session_id}/confirmations/communications.review/preview",
                    json={"values": values},
                )
                self.assertEqual(422, rejected.status_code, rejected.text)
                self.assertIn(expected_message, rejected.json()["detail"]["message"])

        first_values = copy.deepcopy(communication["initialValues"])
        first_values["selectedTransactions"] = ["HTTP_A"]
        first_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": first_values},
        )
        self.assertEqual(200, first_preview.status_code, first_preview.text)
        first_preview_payload = first_preview.json()
        first_effective_binding = next(
            item
            for item in first_preview_payload["effectiveGroup"]
            if item["transactionCodes"] == ["HTTP_A"]
        )
        self.assertEqual(
            "/legacy/shared/http_a", first_effective_binding["http"]["endpointPath"]
        )
        first_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": first_preview_payload["draft"]},
        )
        self.assertEqual(200, first_commit.status_code, first_commit.text)
        first_payload = first_commit.json()
        self.assertEqual({"HTTP_A"}, record.confirmed_communication_codes)
        self.assertIn(
            "communications",
            {
                item["taskId"].split(":", 1)[0]
                for item in first_payload["pendingConfirmations"]
            },
        )
        self.assertIn(
            "HTTP_B、SOCKET_C",
            next(
                item["reason"]
                for item in first_payload["pendingConfirmations"]
                if item["taskId"] == "communications"
            ),
        )
        shared = next(
            item
            for item in first_payload["partialIr"]["communications"]
            if item["communicationId"] == "SHARED_HTTP"
        )
        self.assertEqual(["HTTP_B"], shared["transactionCodes"])
        confirmed_http = next(
            item
            for item in first_payload["partialIr"]["communications"]
            if item["transactionCodes"] == ["HTTP_A"]
        )
        self.assertEqual(
            "/legacy/shared/http_a", confirmed_http["http"]["endpointPath"]
        )
        next_http = {
            item["id"]: item for item in first_payload["confirmationItems"]
        }["communications.review"]
        self.assertEqual(
            ["HTTP_B"], next_http["initialValues"]["selectedTransactions"]
        )
        self.assertEqual(2, next_http["batch"]["remainingCount"])

        second_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": next_http["initialValues"]},
        )
        second_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": second_preview.json()["draft"]},
        )
        self.assertEqual(200, second_commit.status_code, second_commit.text)
        socket_item = {
            item["id"]: item for item in second_commit.json()["confirmationItems"]
        }["communications.review"]
        self.assertEqual("SOCKET", socket_item["batch"]["entryType"])
        self.assertEqual(
            ["SOCKET_C"], socket_item["initialValues"]["selectedTransactions"]
        )
        self.assertEqual(
            "LENGTH_PREFIXED", socket_item["initialValues"]["framing"]
        )

        socket_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": socket_item["initialValues"]},
        )
        socket_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": socket_preview.json()["draft"]},
        )
        self.assertEqual(200, socket_commit.status_code, socket_commit.text)
        final_payload = socket_commit.json()
        self.assertEqual(
            {"HTTP_A", "HTTP_B", "SOCKET_C"},
            record.confirmed_communication_codes,
        )
        self.assertNotIn(
            "communications",
            {
                item["taskId"].split(":", 1)[0]
                for item in final_payload["pendingConfirmations"]
            },
        )
        self.assertNotIn(
            "communications.review",
            [item["id"] for item in final_payload["confirmationItems"]],
        )
        self.assertTrue(final_payload["canContinue"])

    def test_default_full_http_batch_previews_and_commits_a_shared_existing_path(
        self,
    ) -> None:
        started = self._start_mixed_communication_session()
        session_id = started["sessionId"]
        record = _AGENT_SESSIONS[session_id]
        communication = {
            item["id"]: item for item in started["confirmationItems"]
        }["communications.review"]
        values = copy.deepcopy(communication["initialValues"])

        self.assertEqual(["HTTP_A", "HTTP_B"], values["selectedTransactions"])
        self.assertEqual("METHOD_LEVEL", values["routingStrategy"])
        self.assertEqual(
            "/legacy/shared/{transactionCode}", values["endpointTemplate"]
        )

        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": values},
        )
        self.assertEqual(200, preview.status_code, preview.text)
        preview_payload = preview.json()
        selected_bindings = [
            item
            for item in preview_payload["effectiveGroup"]
            if set(item["transactionCodes"]) <= {"HTTP_A", "HTTP_B"}
        ]
        self.assertEqual(
            ["/legacy/shared/http_a", "/legacy/shared/http_b"],
            [item["http"]["endpointPath"] for item in selected_bindings],
        )

        committed = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": preview_payload["draft"]},
        )
        self.assertEqual(200, committed.status_code, committed.text)
        committed_payload = committed.json()
        self.assertEqual({"HTTP_A", "HTTP_B"}, record.confirmed_communication_codes)
        self.assertEqual(
            "SOCKET",
            {
                item["id"]: item
                for item in committed_payload["confirmationItems"]
            }["communications.review"]["batch"]["entryType"],
        )

    def test_direct_manager_full_http_batch_keeps_a_shared_fixed_endpoint(
        self,
    ) -> None:
        started = self._start_mixed_communication_session(
            http_routing_strategy="DIRECT_MANAGER"
        )
        session_id = started["sessionId"]
        communication = {
            item["id"]: item for item in started["confirmationItems"]
        }["communications.review"]
        values = copy.deepcopy(communication["initialValues"])
        self.assertEqual(["HTTP_A", "HTTP_B"], values["selectedTransactions"])
        self.assertEqual("DIRECT_MANAGER", values["routingStrategy"])
        self.assertEqual("/legacy/shared", values["endpointTemplate"])

        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": values},
        )
        self.assertEqual(200, preview.status_code, preview.text)
        preview_payload = preview.json()
        selected_bindings = [
            item
            for item in preview_payload["effectiveGroup"]
            if set(item["transactionCodes"]) <= {"HTTP_A", "HTTP_B"}
        ]
        self.assertEqual(
            ["/legacy/shared", "/legacy/shared"],
            [item["http"]["endpointPath"] for item in selected_bindings],
        )
        self.assertTrue(
            all(
                item["routingStrategy"] == "DIRECT_MANAGER"
                for item in selected_bindings
            )
        )

        committed = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": preview_payload["draft"]},
        )
        self.assertEqual(200, committed.status_code, committed.text)
        committed_http = [
            item
            for item in committed.json()["partialIr"]["communications"]
            if set(item["transactionCodes"]) <= {"HTTP_A", "HTTP_B"}
        ]
        self.assertEqual(selected_bindings, committed_http)

    def test_communication_format_is_selectable_without_explicit_document_evidence(
        self,
    ) -> None:
        started = self._start_mixed_communication_session()
        session_id = started["sessionId"]
        communication = {
            item["id"]: item for item in started["confirmationItems"]
        }["communications.review"]
        values = copy.deepcopy(communication["initialValues"])
        values.update(
            {
                "selectedTransactions": ["HTTP_A"],
                "messageFormat": "XML",
                "contentType": "application/json",
            }
        )

        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": values},
        )

        self.assertEqual(200, preview.status_code, preview.text)
        draft_values = preview.json()["draft"]["values"]
        self.assertEqual("XML", draft_values["messageFormat"])
        self.assertEqual("application/xml", draft_values["contentType"])

    def test_explicit_xml_evidence_locks_format_and_adapts_method_level_path(
        self,
    ) -> None:
        started = self._start_mixed_communication_session(
            document_text="# 通讯协议\n接口报文统一采用 XML 格式。",
            message_format="JSON",
        )
        session_id = started["sessionId"]
        communication = {
            item["id"]: item for item in started["confirmationItems"]
        }["communications.review"]
        message_format_field = next(
            field
            for field in communication["fields"]
            if field["key"] == "messageFormat"
        )
        self.assertEqual("readonly", message_format_field["control"])
        self.assertTrue(message_format_field["readonly"])
        self.assertEqual("XML", communication["initialValues"]["messageFormat"])
        self.assertEqual(
            "application/xml", communication["initialValues"]["contentType"]
        )
        self.assertEqual(
            "/legacy/shared/{transactionCode}",
            communication["initialValues"]["endpointTemplate"],
        )

        values = copy.deepcopy(communication["initialValues"])
        values.update(
            {
                "selectedTransactions": ["HTTP_A"],
                "messageFormat": "JSON",
                "contentType": "application/json",
            }
        )
        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": values},
        )
        self.assertEqual(200, preview.status_code, preview.text)
        preview_payload = preview.json()
        self.assertEqual("XML", preview_payload["draft"]["values"]["messageFormat"])
        self.assertEqual(
            "application/xml", preview_payload["draft"]["values"]["contentType"]
        )

        committed = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": preview_payload["draft"]},
        )
        self.assertEqual(200, committed.status_code, committed.text)
        binding = next(
            item
            for item in committed.json()["partialIr"]["communications"]
            if item["transactionCodes"] == ["HTTP_A"]
        )
        self.assertEqual("XML", binding["messageFormat"])
        self.assertEqual("application/xml", binding["http"]["contentType"])
        self.assertEqual("/legacy/shared/http_a", binding["http"]["endpointPath"])

    def test_real_document_guided_crypto_and_http_communication_flow(
        self,
    ) -> None:
        started = self._start_entry_confirmation_session(real_document=True)
        session_id = started["sessionId"]
        record = _AGENT_SESSIONS[session_id]
        items = {item["id"]: item for item in started["confirmationItems"]}

        before_blocked = copy.deepcopy(record.partial_ir)
        blocked_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": {}},
        )
        blocked_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": {}},
        )
        self.assertEqual(409, blocked_preview.status_code)
        self.assertEqual(409, blocked_commit.status_code)
        self.assertIn("入口交易清单", blocked_preview.json()["detail"]["message"])
        self.assertEqual(before_blocked, record.partial_ir)

        bypass = self.client.put(
            f"/api/agent/{session_id}/groups/cryptography",
            json={"value": record.partial_ir["cryptography"]},
        )
        self.assertEqual(409, bypass.status_code)
        self.assertIn("引导式", bypass.json()["detail"]["message"])

        before_crypto_ir = copy.deepcopy(record.partial_ir)
        before_crypto_pending = copy.deepcopy(record.pending)
        crypto_values = copy.deepcopy(items["cryptography.review"]["initialValues"])
        crypto_values.update(
            {
                "mode": "GCM",
                "ciphertextEncoding": "BASE64",
                "sessionKeyLength": 32,
            }
        )
        crypto_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/cryptography.review/preview",
            json={"values": crypto_values},
        )
        self.assertEqual(200, crypto_preview.status_code, crypto_preview.text)
        crypto_draft = crypto_preview.json()
        self.assertEqual("draft", crypto_draft["status"])
        self.assertIn("确认后才会真正写入 IR", crypto_draft["summary"])
        self.assertEqual(4, len(crypto_draft["effectiveGroup"]["policies"]))
        self.assertEqual("GCM", crypto_draft["draft"]["values"]["mode"])
        self.assertEqual("BASE64", crypto_draft["draft"]["values"]["ciphertextEncoding"])
        self.assertEqual(32, crypto_draft["draft"]["values"]["sessionKeyLength"])
        self.assertTrue(
            all(
                policy["algorithms"]["mode"] == "GCM"
                and policy["ciphertextEncoding"] == "BASE64"
                and policy["sessionKey"]["lengthBytes"] == 32
                for policy in crypto_draft["effectiveGroup"]["policies"]
            )
        )
        self.assertEqual(before_crypto_ir, record.partial_ir)
        self.assertEqual(before_crypto_pending, record.pending)

        tampered_crypto = copy.deepcopy(crypto_draft["draft"])
        tampered_crypto["values"]["selectedTransactions"] = ["cxdk"]
        rejected_crypto = self.client.post(
            f"/api/agent/{session_id}/confirmations/cryptography.review/commit",
            json={"draft": tampered_crypto},
        )
        self.assertEqual(422, rejected_crypto.status_code)
        self.assertEqual(before_crypto_ir, record.partial_ir)

        crypto_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/cryptography.review/commit",
            json={"draft": crypto_draft["draft"]},
        )
        self.assertEqual(200, crypto_commit.status_code, crypto_commit.text)
        crypto_payload = crypto_commit.json()
        self.assertEqual(
            crypto_draft["effectiveGroup"],
            crypto_payload["partialIr"]["cryptography"],
        )
        self.assertFalse(crypto_payload["canContinue"])
        remaining_groups = {
            item["taskId"].split(":", 1)[0]
            for item in crypto_payload["pendingConfirmations"]
        }
        self.assertNotIn("cryptography", remaining_groups)
        self.assertIn("communications", remaining_groups)

        entry_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/preview",
            json={"value": "HTTP"},
        )
        self.assertEqual(200, entry_preview.status_code, entry_preview.text)
        entry_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/commit",
            json={"draft": entry_preview.json()["draft"]},
        )
        self.assertEqual(200, entry_commit.status_code, entry_commit.text)
        communication_item = {
            item["id"]: item for item in entry_commit.json()["confirmationItems"]
        }["communications.review"]
        self.assertFalse(communication_item["blocked"])
        routing_field = next(
            field
            for field in communication_item["fields"]
            if field["key"] == "routingStrategy"
        )
        self.assertEqual(
            {"METHOD_LEVEL", "DIRECT_MANAGER"},
            {option["value"] for option in routing_field["options"]},
        )

        communication_values = copy.deepcopy(communication_item["initialValues"])
        communication_values.update(
            {
                "entryType": "SOCKET",
                "messageFormat": "XML",
                "contentType": "application/xml",
            }
        )
        before_communication_ir = copy.deepcopy(record.partial_ir)
        before_communication_pending = copy.deepcopy(record.pending)
        communication_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": communication_values},
        )
        self.assertEqual(
            200, communication_preview.status_code, communication_preview.text
        )
        communication_draft = communication_preview.json()
        self.assertEqual("HTTP", communication_draft["draft"]["values"]["entryType"])
        self.assertEqual(
            "JSON", communication_draft["draft"]["values"]["messageFormat"]
        )
        self.assertEqual(
            "application/json",
            communication_draft["draft"]["values"]["contentType"],
        )
        self.assertTrue(
            all(
                binding["entryType"] == "HTTP" and "http" in binding
                for binding in communication_draft["effectiveGroup"]
            )
        )
        self.assertEqual(before_communication_ir, record.partial_ir)
        self.assertEqual(before_communication_pending, record.pending)

        tampered_communication = copy.deepcopy(communication_draft["draft"])
        tampered_communication["values"]["entryType"] = "SOCKET"
        rejected_communication = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": tampered_communication},
        )
        self.assertEqual(422, rejected_communication.status_code)
        self.assertEqual(before_communication_ir, record.partial_ir)

        communication_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": communication_draft["draft"]},
        )
        self.assertEqual(200, communication_commit.status_code, communication_commit.text)
        committed_payload = communication_commit.json()
        self.assertEqual(
            communication_draft["effectiveGroup"],
            committed_payload["partialIr"]["communications"],
        )
        self.assertEqual([], committed_payload["pendingConfirmations"])
        self.assertTrue(committed_payload["canContinue"])

    def test_socket_communication_requires_explicit_framing_details(self) -> None:
        started = self._start_entry_confirmation_session(real_document=True)
        session_id = started["sessionId"]
        record = _AGENT_SESSIONS[session_id]
        entry_preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/preview",
            json={"value": "SOCKET"},
        )
        entry_commit = self.client.post(
            f"/api/agent/{session_id}/confirmations/transactions.entryType/commit",
            json={"draft": entry_preview.json()["draft"]},
        )
        self.assertEqual(200, entry_commit.status_code, entry_commit.text)
        communication = {
            item["id"]: item for item in entry_commit.json()["confirmationItems"]
        }["communications.review"]
        values = copy.deepcopy(communication["initialValues"])

        missing_framing = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": values},
        )
        self.assertEqual(422, missing_framing.status_code)
        self.assertIn("framing", missing_framing.json()["detail"]["message"])

        values.update(
            {
                "routingStrategy": "DIRECT_MANAGER",
                "framing": "LENGTH_PREFIXED",
                "lengthHeaderBytes": 4,
            }
        )
        before_ir = copy.deepcopy(record.partial_ir)
        preview = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/preview",
            json={"values": values},
        )
        self.assertEqual(200, preview.status_code, preview.text)
        preview_payload = preview.json()
        self.assertEqual(
            "TRANSACTION_CODE",
            preview_payload["draft"]["values"]["routingStrategy"],
        )
        self.assertTrue(
            all(
                binding["socket"]["framing"] == "LENGTH_PREFIXED"
                and binding["socket"]["lengthHeaderBytes"] == 4
                and binding["socket"]["transactionCodeField"] == "JYDM"
                and "http" not in binding
                for binding in preview_payload["effectiveGroup"]
            )
        )
        self.assertEqual(before_ir, record.partial_ir)

        committed = self.client.post(
            f"/api/agent/{session_id}/confirmations/communications.review/commit",
            json={"draft": preview_payload["draft"]},
        )
        self.assertEqual(200, committed.status_code, committed.text)
        committed_payload = committed.json()
        self.assertEqual(
            preview_payload["effectiveGroup"],
            committed_payload["partialIr"]["communications"],
        )
        self.assertFalse(committed_payload["canContinue"])
        self.assertNotIn(
            "communications",
            {
                item["taskId"].split(":", 1)[0]
                for item in committed_payload["pendingConfirmations"]
            },
        )

    def test_unconfirmed_entry_type_blocks_group_update_and_continue_bypasses(
        self,
    ) -> None:
        started = self._start_entry_confirmation_session()
        session_id = started["sessionId"]
        record = _AGENT_SESSIONS[session_id]
        before_ir = copy.deepcopy(record.partial_ir)
        client_ir = copy.deepcopy(record.partial_ir)
        client_ir["transactions"][0]["entryType"] = "HTTP"

        group_update = self.client.put(
            f"/api/agent/{session_id}/groups/transactions",
            json={"value": client_ir["transactions"]},
        )
        self.assertEqual(409, group_update.status_code)
        self.assertIn("引导式确认", group_update.json()["detail"]["message"])

        with patch("webapp.api.stream_agent_workflow_session") as stream:
            continued = self.client.post(
                f"/api/agent/{session_id}/continue",
                json={"partialIr": client_ir},
            )
        self.assertEqual(409, continued.status_code)
        self.assertIn("请先", continued.json()["detail"]["message"])
        stream.assert_not_called()
        self.assertEqual(before_ir, record.partial_ir)

    def test_agent_start_reuses_paused_workflow_contract(self) -> None:
        artifact = {
            "partialIr": {
                "irVersion": "1.0.0",
                "transactions": [
                    {
                        "transactionCode": "TX_A",
                        "transactionName": "示例查询",
                        "entryType": "HTTP",
                    }
                ],
                "fieldTables": [],
                "codeTables": [],
                "cryptography": {"globalSwitchReference": None, "policies": []},
                "communications": [],
            },
            "pendingConfirmations": [
                {
                    "path": "$.fieldTables",
                    "taskId": "fieldTables",
                    "status": "待人工确认",
                    "reason": "缺少字段表",
                    "attempts": 1,
                }
            ],
            "consistencyFindings": None,
            "semanticConsistencyAudit": None,
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)

        with (
            patch("webapp.api.load_project_env"),
            patch("webapp.api.start_agent_workflow_session", return_value=Session()) as start,
        ):
            response = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={"document": ("interface.md", b"# interface", "text/markdown")},
            )

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("confirmation", payload["stage"])
        self.assertFalse(payload["canContinue"])
        self.assertEqual("fieldTables", payload["pendingConfirmations"][0]["taskId"])
        self.assertEqual([], payload["consistencyFindings"])
        self.assertEqual({}, payload["semanticConsistencyAudit"])
        start.assert_called_once()

        with patch("webapp.api.stream_agent_workflow_session") as stream:
            continued = self.client.post(
                f"/api/agent/{payload['sessionId']}/continue",
                json={"partialIr": payload["partialIr"]},
            )
        self.assertEqual(409, continued.status_code)
        self.assertIn("逐项预览并显式确认", continued.json()["detail"]["message"])
        stream.assert_not_called()

    def test_group_update_confirms_all_fine_grained_items_in_group(self) -> None:
        partial_ir = json.loads((ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8"))
        partial_ir.pop("generationDecisions")
        artifact = {
            "partialIr": partial_ir,
            "pendingConfirmations": [
                {
                    "path": "$.fieldTables[0]",
                    "taskId": "fieldTables:TX_A",
                    "status": "待人工确认",
                    "reason": "核实 TX_A 字段",
                    "attempts": 1,
                },
                {
                    "path": "$.fieldTables[1]",
                    "taskId": "fieldTables:TX_B",
                    "status": "待人工确认",
                    "reason": "核实 TX_B 字段",
                    "attempts": 1,
                },
            ],
            "consistencyFindings": [],
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)

        with (
            patch("webapp.api.load_project_env"),
            patch("webapp.api.start_agent_workflow_session", return_value=Session()),
        ):
            started = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={"document": ("interface.md", b"# interface", "text/markdown")},
            )

        self.assertEqual(200, started.status_code)
        started_payload = started.json()
        self.assertEqual(2, len(started_payload["pendingConfirmations"]))

        response = self.client.put(
            f"/api/agent/{started_payload['sessionId']}/groups/fieldTables",
            json={"value": partial_ir["fieldTables"]},
        )

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual([], payload["pendingConfirmations"])
        self.assertTrue(payload["canContinue"])

    def test_missing_communication_field_blocks_continue_bypass(self) -> None:
        partial_ir = json.loads(
            (ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8")
        )
        partial_ir.pop("generationDecisions")
        artifact = {
            "partialIr": partial_ir,
            "pendingConfirmations": [],
            "consistencyFindings": [],
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)

        with (
            patch("webapp.api.load_project_env"),
            patch("webapp.api.start_agent_workflow_session", return_value=Session()),
        ):
            started = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={"document": ("interface.md", b"# interface", "text/markdown")},
            )

        self.assertEqual(200, started.status_code)
        started_payload = started.json()
        self.assertEqual([], started_payload["pendingConfirmations"])

        record = _AGENT_SESSIONS[started_payload["sessionId"]]
        record.partial_ir["communications"][0].pop("characterEncoding")
        expected_server_ir = copy.deepcopy(record.partial_ir)
        untrusted_client_ir = copy.deepcopy(partial_ir)
        untrusted_client_ir["communications"][0]["http"]["endpointPath"] = (
            "/client-must-not-override-server-state"
        )

        with patch("webapp.api.stream_agent_workflow_session") as stream:
            response = self.client.post(
                f"/api/agent/{started_payload['sessionId']}/continue",
                json={"partialIr": untrusted_client_ir},
            )

        self.assertEqual(409, response.status_code)
        self.assertIn("待确认项", response.json()["detail"]["message"])
        stream.assert_not_called()
        self.assertEqual(expected_server_ir, record.partial_ir)
        self.assertNotEqual(
            "/client-must-not-override-server-state",
            record.partial_ir["communications"][0]["http"]["endpointPath"],
        )

    def test_generated_project_remains_downloadable_after_app_restart(self) -> None:
        partial_ir = json.loads(
            (ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8")
        )
        partial_ir.pop("generationDecisions")
        run_dir = self.temp_path / "run"
        project_path = run_dir / "java-project"
        project_path.mkdir(parents=True)
        (project_path / "README.md").write_text("persistent project", encoding="utf-8")
        (project_path / "Existing.txt").write_text("preserved", encoding="utf-8")
        source_path = project_path / "src" / "NewAdapter.java"
        source_path.parent.mkdir()
        source_path.write_text("class NewAdapter {}", encoding="utf-8")
        compiled_path = project_path / "target" / "classes" / "NewAdapter.class"
        compiled_path.parent.mkdir(parents=True)
        compiled_path.write_bytes(b"compiled-output")
        build_output = project_path / "build" / "tmp" / "build.log"
        build_output.parent.mkdir(parents=True)
        build_output.write_text("temporary build output", encoding="utf-8")
        workflow_report_path = run_dir / "workflow-report.json"
        workflow_report_path.write_text('{"status":"completed"}', encoding="utf-8")
        validation_report_path = run_dir / "validation-report.json"
        validation_report = {
            "passed": True,
            "summary": {"total": 1, "passed": 1, "issueCount": 0},
            "checks": [],
        }
        validation_report_path.write_text(
            json.dumps(validation_report),
            encoding="utf-8",
        )
        document_path = self.temp_path / "interface.md"
        document_path.write_text("# interface", encoding="utf-8")
        session_id = "persistent-session"
        workflow = SimpleNamespace(run_dir=run_dir, interrupt_payload={})
        _AGENT_SESSIONS[session_id] = AgentRecord(
            workflow=workflow,
            partial_ir=partial_ir,
            pending=[],
            document_path=document_path,
            task_mode=EXTEND_TASK_MODE,
        )
        final_state = {
            "status": "completed",
            "validationPassed": True,
            "generationAttempts": 1,
            "events": [{"node": "workflow", "status": "completed"}],
            "validationReport": validation_report,
            "validationReportPath": str(validation_report_path),
            "generatedProjectPath": str(project_path),
            "generationManifest": {
                "changes": [
                    {"path": "README.md", "operation": "MODIFY"},
                    {"path": "src/NewAdapter.java", "operation": "ADD"},
                ]
            },
        }

        with (
            patch("webapp.api.stream_agent_workflow_session", return_value=iter(())),
            patch("webapp.api.workflow_session_state", return_value=final_state),
        ):
            response = self.client.post(
                f"/api/agent/{session_id}/continue",
                json={"partialIr": partial_ir},
            )

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(
            {
                "README.md": "MODIFIED",
                "Existing.txt": "EXISTING",
                "src/NewAdapter.java": "ADDED",
            },
            {
                item["path"]: item["changeType"]
                for item in payload["generatedFiles"]
            },
        )
        task_id = payload["taskId"]
        self.assertEqual(
            f"/api/tasks/{task_id}/artifacts/project",
            payload["downloads"]["project"],
        )
        self.assertNotIn(session_id, _AGENT_SESSIONS)
        released_after_generation = self.client.delete(f"/api/agent/{session_id}")
        self.assertEqual(200, released_after_generation.status_code)
        self.assertEqual(
            {"sessionId": session_id, "released": False, "alreadyReleased": True},
            released_after_generation.json(),
        )

        restarted_client = TestClient(
            create_app(
                task_database=self.database_path,
                load_auth_from_environment=False,
            )
        )
        try:
            listed = restarted_client.get("/api/tasks")
            detail = restarted_client.get(f"/api/tasks/{task_id}")
            downloaded = restarted_client.get(
                f"/api/tasks/{task_id}/artifacts/project"
            )
            previewed = restarted_client.get(
                f"/api/tasks/{task_id}/source",
                params={"path": "README.md"},
            )
            rejected_path = restarted_client.get(
                f"/api/tasks/{task_id}/source",
                params={"path": "../README.md"},
            )
        finally:
            restarted_client.close()

        self.assertEqual(200, listed.status_code)
        self.assertEqual(task_id, listed.json()["tasks"][0]["taskId"])
        self.assertEqual(200, detail.status_code)
        task = detail.json()
        self.assertEqual("interface.md", task["sourceFilename"])
        self.assertTrue(task["validationPassed"])
        self.assertEqual(3, len(task["artifacts"]))
        self.assertEqual(200, downloaded.status_code)
        self.assertEqual("application/zip", downloaded.headers["content-type"])
        self.assertTrue(downloaded.content.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(downloaded.content)) as project_archive:
            archived_names = project_archive.namelist()
        self.assertNotIn("target/classes/NewAdapter.class", archived_names)
        self.assertNotIn("build/tmp/build.log", archived_names)
        self.assertEqual(200, previewed.status_code)
        self.assertEqual("markdown", previewed.json()["language"])
        self.assertEqual("persistent project", previewed.json()["content"])
        self.assertEqual(400, rejected_path.status_code)
        self.assertIn("源码路径无效", rejected_path.json()["detail"]["message"])

    def test_extension_generated_files_fall_back_to_existing_without_valid_changes(
        self,
    ) -> None:
        project_path = self.temp_path / "extension-project"
        source_path = project_path / "src" / "ExistingAdapter.java"
        source_path.parent.mkdir(parents=True)
        source_path.write_text("class ExistingAdapter {}", encoding="utf-8")
        (project_path / "README.md").write_text("existing project", encoding="utf-8")

        malformed_manifests = (None, {}, {"changes": "not-a-list"})
        for manifest in malformed_manifests:
            with self.subTest(manifest=manifest):
                files = _generated_files(
                    project_path,
                    manifest,
                    extension_project=True,
                )
                self.assertEqual(
                    {
                        "README.md": "EXISTING",
                        "src/ExistingAdapter.java": "EXISTING",
                    },
                    {item["path"]: item["changeType"] for item in files},
                )

if __name__ == "__main__":
    unittest.main()
