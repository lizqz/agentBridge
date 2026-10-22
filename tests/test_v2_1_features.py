"""v2.1 新增机制的测试：Normalizer、质量门禁、Ed25519 签名、golden-file、插件。

全部不依赖 javac，在纯 Python 环境下可运行。
"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ir_pipeline.document import DocumentEvidence
from ir_pipeline.normalizer import (
    NormalizerConfig,
    NormalizerReport,
    normalize_evidence,
    _to_lower_camel,
    _normalize_whitespace,
    _normalize_dates,
)
from ir_pipeline.quality_gate import (
    GateReport,
    REQUIRED_SECTIONS,
    run_quality_gate,
    _check_completeness,
    _detect_conflicts,
    _assign_confidence,
)
from ir_engine.signing import (
    generate_signing_keypair,
    sign_report,
    verify_signed_report,
)
from ir_engine.golden import (
    check_golden_files,
    save_golden_files,
)
from ir_engine.plugins import (
    GeneratorPlugin,
    PluginRegistry,
    PluginCoreConflictError,
)
from ir_engine.managed import ProjectWriter, IgnoreRules


def _make_evidence(
    text: str = "",
    paragraphs: list[str] | None = None,
    field_tables: list[dict] | None = None,
    code_tables: list[dict] | None = None,
    tables: list[dict] | None = None,
    samples: list[dict] | None = None,
) -> DocumentEvidence:
    """构造测试用 DocumentEvidence。"""
    return DocumentEvidence(
        source_name="test.docx",
        source_path="/tmp/test.docx",
        text=text or "TCP 长连接 报文格式 XML 交易码 BDC163",
        paragraphs=paragraphs or ["TCP 长连接", "报文 XML", "交易 BDC163"],
        fragments=[],
        tables=tables or [],
        field_tables=field_tables or [{"transactionCode": "BDC163", "fields": []}],
        code_tables=code_tables or [],
        samples=samples or [],
        redaction_count=0,
    )


class NormalizerTests(unittest.TestCase):
    """测试阶段 ⓪：Normalizer 预处理规则。"""

    def test_whitespace_normalization(self) -> None:
        text = "  hello   world  \n\n\n  foo  "
        result, changes = _normalize_whitespace(text)
        self.assertNotIn("   ", result)
        self.assertTrue(changes)

    def test_lower_camel_conversion(self) -> None:
        self.assertEqual(_to_lower_camel("ACCT_NO"), "acctNo")
        self.assertEqual(_to_lower_camel("acct_no"), "acctNo")
        self.assertEqual(_to_lower_camel("AccountName"), "accountName")
        self.assertEqual(_to_lower_camel("ACCTNO"), "acctno")
        self.assertEqual(_to_lower_camel("tx_code"), "txCode")

    def test_date_normalization(self) -> None:
        text = "日期 2024-03-15 和 2024/1/5"
        result, changes = _normalize_dates(text)
        self.assertIn("20240315", result)
        self.assertIn("20240105", result)
        self.assertEqual(len(changes), 2)

    def test_full_normalize_evidence(self) -> None:
        evidence = _make_evidence(
            text="日期 2024-03-15\n\n\n金额 Decimal(10,4)",
            field_tables=[{
                "transactionCode": "BDC163",
                "requestFields": [
                    {"name": "ACCT_NO", "type": {"documentType": "Char(20)", "targetType": "STRING"}, "required": True},
                    {"name": "ACCT_NO", "type": {"documentType": "Char(20)", "targetType": "STRING"}, "required": True},
                ],
                "responseFields": [],
            }],
            code_tables=[{
                "codeSetId": "docType",
                "values": [{"code": "1", "meaning": "身份证"}, {"code": "2", "meaning": "护照"}],
            }],
        )
        normalized, report = normalize_evidence(evidence)
        self.assertTrue(report.rules_applied)
        # 字段名标准化
        ft = normalized.field_tables[0]
        names = [f["name"] for f in ft["requestFields"]]
        self.assertIn("acctNo", names)
        # 去重
        self.assertEqual(names.count("acctNo"), 1)
        # 码值补零
        ct = normalized.code_tables[0]
        codes = [str(v["code"]) for v in ct["values"]]
        self.assertIn("01", codes)
        self.assertIn("02", codes)


class QualityGateTests(unittest.TestCase):
    """测试阶段 ⓪.5：文档质量门禁。"""

    def test_completeness_reject_missing_required(self) -> None:
        evidence = _make_evidence(text="一些文本", field_tables=[], paragraphs=["仅有一些文字"])
        result = _check_completeness(evidence)
        self.assertFalse(result["canProceed"])
        self.assertTrue(len(result["missingRequired"]) > 0)

    def test_completeness_accept(self) -> None:
        evidence = _make_evidence(
            text="TCP HTTP 通信方式 XML JSON 报文格式 BDC163 交易码",
            field_tables=[{"transactionCode": "BDC163", "fields": [{"name": "acctNo"}]}],
            paragraphs=["TCP 长连接", "XML 报文", "交易 BDC163"],
        )
        result = _check_completeness(evidence)
        self.assertTrue(result["canProceed"])

    def test_conflict_detection(self) -> None:
        evidence = _make_evidence(
            field_tables=[{
                "transactionCode": "BDC163",
                "requestFields": [
                    {"name": "acctNo", "type": {"documentType": "Char(20)", "targetType": "STRING"}, "required": True},
                    {"name": "acctNo", "type": {"documentType": "Char(26)", "targetType": "STRING"}, "required": True},
                ],
                "responseFields": [],
            }],
        )
        conflicts = _detect_conflicts(evidence)
        self.assertTrue(len(conflicts) > 0)
        self.assertEqual(conflicts[0].kind, "FIELD_DEFINITION")

    def test_confidence_distribution(self) -> None:
        evidence = _make_evidence(
            field_tables=[{
                "transactionCode": "BDC163",
                "requestFields": [
                    {"name": "f1"}, {"name": "f2"},
                ],
                "responseFields": [{"name": "f3"}],
            }],
            code_tables=[{"codeSetId": "cs1", "values": [{"code": "01", "meaning": "A"}]}],
            samples=[{"data": "sample1"}],
            paragraphs=["some long enough prose paragraph here"],
        )
        dist = _assign_confidence(evidence)
        self.assertGreater(dist["HIGH"], 0)
        self.assertGreater(dist["MEDIUM"], 0)
        self.assertGreater(dist["LOW"], 0)

    def test_gate_report_action_accept(self) -> None:
        evidence = _make_evidence(
            text="TCP HTTP 通信 XML JSON 报文 BDC163 交易码",
            field_tables=[{"transactionCode": "BDC163", "fields": [{"name": "acctNo"}]}],
            paragraphs=["TCP 长连接", "XML 报文", "交易 BDC163"],
        )
        report = run_quality_gate(evidence)
        self.assertEqual(report.action, "accept")

    def test_gate_report_action_reject(self) -> None:
        evidence = _make_evidence(
            text="只有一些文字",
            field_tables=[],
            paragraphs=["只有一些文字"],
        )
        report = run_quality_gate(evidence)
        self.assertEqual(report.action, "reject")


class SigningTests(unittest.TestCase):
    """测试 Ed25519 签名与验签。"""

    def test_sign_and_verify(self) -> None:
        signing_key, _ = generate_signing_keypair()
        report = {
            "passed": True,
            "status": "passed",
            "summary": {"total": 4, "passed": 4, "failed": 0, "issueCount": 0},
            "checks": [{"id": "compile", "passed": True, "issues": []}],
        }
        signed = sign_report(report, signing_key)
        self.assertIn("signature", signed)
        self.assertEqual(signed["signature"]["alg"], "ed25519")
        self.assertTrue(verify_signed_report(signed))

    def test_tampered_report_fails(self) -> None:
        signing_key, _ = generate_signing_keypair()
        report = {
            "passed": True,
            "status": "passed",
            "summary": {"total": 4, "passed": 4, "failed": 0, "issueCount": 0},
            "checks": [],
        }
        signed = sign_report(report, signing_key)
        # 篡改 payload
        signed["payload"]["passed"] = False
        self.assertFalse(verify_signed_report(signed))

    def test_invalid_bundle_returns_false(self) -> None:
        self.assertFalse(verify_signed_report({"payload": {}, "signature": {}}))
        self.assertFalse(verify_signed_report({"payload": "not dict", "signature": {}}))


class GoldenFileTests(unittest.TestCase):
    """测试 golden-file 确定性基础设施。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_project(self) -> Path:
        proj = self.tmp / "project"
        proj.mkdir()
        (proj / "pom.xml").write_text("<project/>", encoding="utf-8")
        (proj / "README.md").write_text("readme", encoding="utf-8")
        sub = proj / "src" / "main"
        sub.mkdir(parents=True)
        (sub / "App.java").write_text("class App {}", encoding="utf-8")
        return proj

    def test_save_and_check_match(self) -> None:
        proj = self._make_project()
        golden = self.tmp / "golden"
        save_golden_files(proj, golden)
        result = check_golden_files(proj, golden)
        self.assertTrue(result["passed"])
        self.assertGreater(len(result["matched"]), 0)

    def test_detect_modification(self) -> None:
        proj = self._make_project()
        golden = self.tmp / "golden"
        save_golden_files(proj, golden)
        (proj / "README.md").write_text("modified", encoding="utf-8")
        result = check_golden_files(proj, golden)
        self.assertFalse(result["passed"])
        self.assertGreater(len(result["mismatched"]), 0)

    def test_detect_missing_file(self) -> None:
        proj = self._make_project()
        golden = self.tmp / "golden"
        save_golden_files(proj, golden)
        (proj / "src" / "main" / "App.java").unlink()
        result = check_golden_files(proj, golden)
        self.assertFalse(result["passed"])
        self.assertGreater(len(result["missing"]), 0)

    def test_missing_golden_dir(self) -> None:
        proj = self._make_project()
        result = check_golden_files(proj, self.tmp / "nonexistent")
        self.assertFalse(result["passed"])


class PluginTests(unittest.TestCase):
    """测试 GeneratorPlugin 协议与注册表。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_plugin_writes_non_core_file(self) -> None:
        class EchoPlugin:
            name = "echo"
            version = "1.0"
            priority = 10
            supported_roles = ()
            template_dir = Path(".")

            def render(self, context):
                return {"docs/PLUGIN.md": "# Echo Plugin\n"}

            def validate(self, context):
                return []

        proj = self.tmp / "project"
        proj.mkdir()
        writer = ProjectWriter(proj, IgnoreRules.parse([]))
        registry = PluginRegistry()
        registry.register(EchoPlugin())
        results = registry.apply({}, writer)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "echo")
        self.assertTrue((proj / "docs" / "PLUGIN.md").is_file())

    def test_plugin_cannot_overwrite_core_file(self) -> None:
        class BadPlugin:
            name = "bad"
            version = "1.0"
            priority = 5
            supported_roles = ()
            template_dir = Path(".")

            def render(self, context):
                return {"pom.xml": "hijacked"}

            def validate(self, context):
                return []

        proj = self.tmp / "project"
        proj.mkdir()
        writer = ProjectWriter(proj, IgnoreRules.parse([]))
        registry = PluginRegistry()
        registry.register(BadPlugin())
        with self.assertRaises(PluginCoreConflictError):
            registry.apply({}, writer)

    def test_plugin_priority_ordering(self) -> None:
        written: list[str] = []

        class HighPriority:
            name = "high"
            version = "1.0"
            priority = 1
            supported_roles = ()
            template_dir = Path(".")

            def render(self, context):
                written.append("high")
                return {"docs/high.md": "high"}

            def validate(self, context):
                return []

        class LowPriority:
            name = "low"
            version = "1.0"
            priority = 99
            supported_roles = ()
            template_dir = Path(".")

            def render(self, context):
                written.append("low")
                return {"docs/low.md": "low"}

            def validate(self, context):
                return []

        proj = self.tmp / "project"
        proj.mkdir()
        writer = ProjectWriter(proj, IgnoreRules.parse([]))
        registry = PluginRegistry()
        registry.register(LowPriority())
        registry.register(HighPriority())
        registry.apply({}, writer)
        self.assertEqual(written, ["high", "low"])


class SchemaBackwardCompatTests(unittest.TestCase):
    """测试带 qualityMetadata 的 IR 仍能验证通过，不带也仍合法。"""

    def test_ir_without_quality_metadata_passes_schema(self) -> None:
        import jsonschema
        from ir_engine.common import DEFAULT_SCHEMA
        ir = json.loads(
            (Path(__file__).resolve().parents[1] / "ir" / "example-ir.json").read_text("utf-8")
        )
        schema = json.loads(DEFAULT_SCHEMA.read_text("utf-8"))
        jsonschema.validate(ir, schema)

    def test_ir_with_quality_metadata_passes_schema(self) -> None:
        import jsonschema
        from ir_engine.common import DEFAULT_SCHEMA
        ir = json.loads(
            (Path(__file__).resolve().parents[1] / "ir" / "example-ir.json").read_text("utf-8")
        )
        ir["qualityMetadata"] = {
            "confidenceDistribution": {"HIGH": 10, "MEDIUM": 2, "LOW": 1},
            "conflictsResolved": [{"item": "test", "arbitration": "main_body", "reason": "test"}],
            "inferenceCandidates": [],
        }
        schema = json.loads(DEFAULT_SCHEMA.read_text("utf-8"))
        jsonschema.validate(ir, schema)

    def test_ir_with_field_confidence_passes_schema(self) -> None:
        import jsonschema
        from ir_engine.common import DEFAULT_SCHEMA
        ir = json.loads(
            (Path(__file__).resolve().parents[1] / "ir" / "example-ir.json").read_text("utf-8")
        )
        if ir.get("fieldTables"):
            ir["fieldTables"][0]["requestFields"][0]["confidence"] = "HIGH"
            ir["fieldTables"][0]["requestFields"][0]["source"] = "STRUCTURED_TABLE"
        schema = json.loads(DEFAULT_SCHEMA.read_text("utf-8"))
        jsonschema.validate(ir, schema)


if __name__ == "__main__":
    unittest.main()
