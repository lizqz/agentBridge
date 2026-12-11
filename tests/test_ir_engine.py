from __future__ import annotations

import copy
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ir_engine.generator import generate_project
from ir_engine.validator import validate_project
from ir_pipeline.decision import decide_complete_ir

ROOT = Path(__file__).resolve().parents[1]
IR_PATH = ROOT / "ir" / "example-ir.json"


def project_bytes(project: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(project)): path.read_bytes()
        for path in sorted(project.rglob("*"))
        if path.is_file()
    }


def failed_check_ids(report: dict[str, Any]) -> set[str]:
    return {
        check["id"]
        for check in report["checks"]
        if not check["passed"]
    }


def issue_codes(report: dict[str, Any], check_id: str) -> set[str]:
    check = next(item for item in report["checks"] if item["id"] == check_id)
    return {issue["code"] for issue in check["issues"]}


def four_transaction_ir() -> dict[str, Any]:
    ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
    codes = ["ZJSZ003", "ZJSZ001", "ZJSZ004", "ZJSZ002"]
    contracts = {
        "ZJSZ001": "OPERATE",
        "ZJSZ002": "OPERATE",
        "ZJSZ003": "INTERACT",
        "ZJSZ004": "INTERACT",
    }

    transaction_template = ir["transactions"][0]
    ir["transactions"] = [
        {
            **copy.deepcopy(transaction_template),
            "transactionCode": code,
            "transactionName": f"{code} 四交易映射回归测试",
        }
        for code in codes
    ]

    table_template = ir["fieldTables"][0]
    ir["fieldTables"] = []
    for code in ["ZJSZ002", "ZJSZ004", "ZJSZ001", "ZJSZ003"]:
        table = copy.deepcopy(table_template)
        table["transactionCode"] = code
        ir["fieldTables"].append(table)

    for table in ir["codeTables"]:
        table["transactionCodes"] = ["ZJSZ004", "ZJSZ002", "ZJSZ003", "ZJSZ001"]

    policy_template = ir["cryptography"]["policies"][0]
    ir["cryptography"]["policies"] = []
    for code in ["ZJSZ001", "ZJSZ004", "ZJSZ002", "ZJSZ003"]:
        policy = copy.deepcopy(policy_template)
        policy["transactionCode"] = code
        ir["cryptography"]["policies"].append(policy)

    ir["communications"][0]["transactionCodes"] = [
        "ZJSZ004",
        "ZJSZ001",
        "ZJSZ003",
        "ZJSZ002",
    ]

    artifacts_by_code: dict[str, dict[str, Any]] = {}
    for code in codes:
        class_base = code[:1] + code[1:].lower()
        artifacts_by_code[code] = {
            "transactionCode": code,
            "apiContract": contracts[code],
            "classBaseName": class_base,
            "apiMethodName": class_base[:1].lower() + class_base[1:],
            "requestClassName": class_base + "Request",
            "responseClassName": class_base + "Response",
            "interactClassName": class_base + "InteractImpl",
            "managerClassName": class_base + "Manager",
            "contextClassName": class_base + "Context",
        }
    decisions = ir["generationDecisions"]
    decisions["artifactNames"] = [
        artifacts_by_code[code]
        for code in ["ZJSZ002", "ZJSZ003", "ZJSZ001", "ZJSZ004"]
    ]

    stub_template = decisions["businessStubs"][0]
    decisions["businessStubs"] = []
    for code in ["ZJSZ004", "ZJSZ002", "ZJSZ003", "ZJSZ001"]:
        stub = copy.deepcopy(stub_template)
        stub.update(
            {
                "stubId": f"{code}_BUSINESS",
                "transactionCode": code,
                "className": artifacts_by_code[code]["managerClassName"],
            }
        )
        decisions["businessStubs"].append(stub)

    persistence_template = decisions["persistencePlans"][0]
    decisions["persistencePlans"] = []
    for code in ["ZJSZ003", "ZJSZ002", "ZJSZ004", "ZJSZ001"]:
        plan = copy.deepcopy(persistence_template)
        plan["transactionCode"] = code
        decisions["persistencePlans"].append(plan)

    seam_templates = decisions["adaptationSeams"]
    decisions["adaptationSeams"] = []
    for code in ["ZJSZ002", "ZJSZ001", "ZJSZ004", "ZJSZ003"]:
        for seam_template in seam_templates:
            seam = copy.deepcopy(seam_template)
            seam["seamId"] = seam["seamId"].replace("TX_A", code)
            seam["transactionCode"] = code
            decisions["adaptationSeams"].append(seam)

    for item in decisions["regionProfileItems"]:
        if item["appliesToTransactions"]:
            item["appliesToTransactions"] = [
                "ZJSZ001",
                "ZJSZ003",
                "ZJSZ002",
                "ZJSZ004",
            ]
    return ir


@unittest.skipUnless(shutil.which("javac"), "javac is required")
class IrTemplateEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="ir-engine-test-")
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def generated_project(self) -> Path:
        project = self.temp_path / "project"
        generate_project(IR_PATH, project)
        return project

    def test_example_project_is_deterministic_and_passes_all_checks(self) -> None:
        first = self.temp_path / "first"
        second = self.temp_path / "second"
        generate_project(IR_PATH, first)
        generate_project(IR_PATH, second)

        self.assertEqual(project_bytes(first), project_bytes(second))
        report = validate_project(IR_PATH, first)
        # 无 Maven 时编译检查标记 skipped、报告为 partial；关键是没有失败项
        self.assertIn(report["status"], {"passed", "partial"})
        self.assertFalse(report["status"] == "failed")
        self.assertEqual(5, report["summary"]["total"])
        self.assertEqual(0, report["summary"]["failed"])
        self.assertEqual(0, report["summary"]["issueCount"])
        self.assertEqual(
            5,
            report["summary"]["passed"] + report["summary"]["skipped"],
        )

    def test_unreferenced_code_table_is_not_generated_or_expected(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        unused_table = copy.deepcopy(ir["codeTables"][0])
        unused_table.update(
            {
                "codeSetId": "UNUSED_SOURCE",
                "dimensionName": "UNUSED_DIMENSION",
                "dimensionDescription": "未被任何字段引用的码值维度",
            }
        )
        unused_table_with_colliding_class = copy.deepcopy(unused_table)
        unused_table_with_colliding_class.update(
            {
                "codeSetId": "UNUSED-SOURCE",
                "codeSetRole": "TARGET",
            }
        )
        ir["codeTables"].extend(
            [unused_table, unused_table_with_colliding_class]
        )
        ir_path = self.temp_path / "unreferenced-code-table-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "unreferenced-code-table-project"

        manifest = generate_project(ir_path, project)
        report = validate_project(ir_path, project)

        self.assertEqual(
            ["CATEGORY_SOURCE", "CATEGORY_TARGET", "COMMON_RESULT"],
            [item["codeSetId"] for item in manifest["codeTables"]],
        )
        self.assertFalse(list(project.rglob("UnusedSourceCode.java")))
        ir_landing = next(
            item for item in report["checks"] if item["id"] == "ir_landing"
        )
        self.assertEqual(3, ir_landing["details"]["codeSetCount"])
        self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False, indent=2))

    def test_zero_referenced_dimensions_generate_only_public_result_enum(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        for table in ir["fieldTables"]:
            for direction in ("requestFields", "responseFields"):
                for field in table[direction]:
                    field.pop("codeDimension", None)
        ir["generationDecisions"]["adaptationSeams"] = [
            seam
            for seam in ir["generationDecisions"]["adaptationSeams"]
            if seam["kind"] != "CODE_MAPPING"
        ]
        ir_path = self.temp_path / "zero-code-dimensions-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "zero-code-dimensions-project"

        manifest = generate_project(ir_path, project)
        report = validate_project(ir_path, project)

        self.assertEqual(
            ["COMMON_RESULT"],
            [item["codeSetId"] for item in manifest["codeTables"]],
        )
        enum_path = (
            project
            / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
            / "constant/GeneratedCodeEnum.java"
        )
        self.assertTrue(enum_path.exists())
        ir_landing = next(
            item for item in report["checks"] if item["id"] == "ir_landing"
        )
        self.assertEqual(1, ir_landing["details"]["codeSetCount"])
        self.assertEqual(2, ir_landing["details"]["codeValueCount"])
        self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False, indent=2))

    def test_referenced_dimension_keeps_source_and_target_code_tables(self) -> None:
        project = self.temp_path / "source-target-code-tables-project"

        manifest = generate_project(IR_PATH, project)
        report = validate_project(IR_PATH, project)

        self.assertEqual(
            {"CATEGORY_SOURCE", "CATEGORY_TARGET", "COMMON_RESULT"},
            {item["codeSetId"] for item in manifest["codeTables"]},
        )
        enum_path = next(project.rglob("GeneratedCodeEnum.java"))
        source = enum_path.read_text(encoding="utf-8")
        self.assertIn("public enum CategoryTypeSource {", source)
        self.assertIn("public enum CategoryTypeTarget {", source)
        self.assertIn('CODE_A("A"', source)
        self.assertIn('CODE_01("01"', source)
        self.assertFalse(list(project.rglob("CategorySourceCode.java")))
        self.assertFalse(list(project.rglob("CategoryTargetCode.java")))
        self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False, indent=2))

    def test_four_transactions_map_to_their_own_interact_methods(self) -> None:
        ir = four_transaction_ir()
        ir_path = self.temp_path / "four-transactions-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "four-transactions-project"

        generate_project(ir_path, project)

        decisions = ir["generationDecisions"]
        artifacts = decisions["artifactNames"]
        transaction_methods = {item["apiMethodName"] for item in artifacts}
        project_config = decisions["project"]
        java_root = (
            project
            / project_config["modules"]["impl"]
            / "src/main/java"
            / Path(*project_config["basePackage"].split("."))
        )
        for artifact in artifacts:
            with self.subTest(transactionCode=artifact["transactionCode"]):
                source = (
                    java_root
                    / "impl"
                    / f"{artifact['interactClassName']}.java"
                ).read_text(encoding="utf-8")
                override_methods = re.findall(
                    r"@Override\s+public\s+\S+\s+"
                    r"([A-Za-z_$][A-Za-z0-9_$]*)\s*\(",
                    source,
                )
                transaction_overrides = [
                    method for method in override_methods if method in transaction_methods
                ]
                self.assertEqual(
                    [artifact["apiMethodName"]],
                    transaction_overrides,
                    f"{artifact['interactClassName']} 覆盖了其他交易的方法",
                )
                self.assertRegex(
                    source,
                    rf"public\s+{re.escape(artifact['responseClassName'])}\s+"
                    rf"{re.escape(artifact['apiMethodName'])}\s*\(\s*"
                    rf"{re.escape(artifact['requestClassName'])}\s+request\s*\)",
                )

        report = validate_project(ir_path, project)
        compile_check = next(
            item for item in report["checks"] if item["id"] == "compile"
        )
        self.assertTrue(
            compile_check["passed"],
            "\n".join(compile_check["details"].get("diagnostics", [])),
        )
        self.assertEqual(0, compile_check["details"]["exitCode"])
        self.assertEqual([], compile_check["details"]["diagnostics"])
        self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False, indent=2))

    def test_deferred_crypto_references_land_in_generated_project(self) -> None:
        partial_ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        partial_ir.pop("generationDecisions", None)
        policy = partial_ir["cryptography"]["policies"][0]
        policy["algorithms"]["mode"] = {
            "referenceType": "DEPLOYMENT_PLACEHOLDER",
            "referenceName": "TBD_TX_A_CRYPTO_MODE",
        }
        policy["ciphertextEncoding"] = {
            "referenceType": "DEPLOYMENT_PLACEHOLDER",
            "referenceName": "TBD_TX_A_CIPHERTEXT_ENCODING",
        }
        policy["sessionKey"]["lengthBytes"] = {
            "referenceType": "DEPLOYMENT_PLACEHOLDER",
            "referenceName": "TBD_TX_A_SESSION_KEY_LENGTH_BYTES",
        }
        complete_ir = decide_complete_ir(
            {"partialIr": partial_ir, "complete": True}
        ).ir
        ir_path = self.temp_path / "deferred-ir.json"
        ir_path.write_text(
            json.dumps(complete_ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "deferred-project"

        generate_project(ir_path, project)
        report = validate_project(ir_path, project)

        self.assertIn(report["status"], {"passed", "partial"})
        self.assertFalse(report["status"] == "failed")
        metadata = (
            project
            / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter/config"
            / "GeneratedRegionProfileItems.java"
        ).read_text(encoding="utf-8")
        self.assertIn("TBD_TX_A_CRYPTO_MODE", metadata)
        self.assertIn("TBD_TX_A_SESSION_KEY_LENGTH_BYTES", metadata)

    def test_standard_target_build_outputs_do_not_change_ir_landing(self) -> None:
        project = self.generated_project()
        compiled = project / "gjjadapter-service-api/target/classes/Generated.class"
        compiled.parent.mkdir(parents=True)
        compiled.write_bytes(b"compiled-output")

        report = validate_project(IR_PATH, project)

        self.assertTrue(report["passed"])

    def test_socket_entry_variant_generates_and_validates(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        ir["transactions"][0]["entryType"] = "SOCKET"
        communication = ir["communications"][0]
        communication["entryType"] = "SOCKET"
        communication["routingStrategy"] = "TRANSACTION_CODE"
        communication.pop("http")
        communication["socket"] = {
            "framing": "LENGTH_PREFIXED",
            "lengthHeaderBytes": 4,
            "transactionCodeField": "transactionCode",
        }
        ir_path = self.temp_path / "socket-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "socket-project"

        generate_project(ir_path, project)
        report = validate_project(ir_path, project)

        self.assertTrue(report["passed"])
        self.assertTrue(
            list(project.rglob("ExampleQuerySocketHandler.java")),
            "socket IR should generate a SocketHandler entry",
        )
        self.assertFalse(list(project.rglob("ExampleQueryController.java")))

    def test_all_ir_target_types_generate_compilable_dto_fields(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        type_fields = [
            ("integerValue", "INTEGER", {}),
            ("longValue", "LONG", {}),
            ("decimalValue", "DECIMAL", {"precision": 16, "scale": 2}),
            ("booleanValue", "BOOLEAN", {}),
            ("dateValue", "DATE", {}),
            ("datetimeValue", "DATETIME", {}),
            ("objectValue", "OBJECT", {}),
            ("arrayValue", "ARRAY", {"itemType": "DECIMAL"}),
            ("binaryValue", "BINARY", {}),
        ]
        for name, target_type, type_details in type_fields:
            ir["fieldTables"][0]["responseFields"].append(
                {
                    "name": name,
                    "description": f"{target_type} 类型测试字段",
                    "type": {
                        "documentType": target_type,
                        "targetType": target_type,
                        **type_details,
                    },
                    "required": False,
                }
            )
        ir_path = self.temp_path / "types-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "types-project"

        generate_project(ir_path, project)
        report = validate_project(ir_path, project)

        self.assertTrue(report["passed"])
        response = next(project.rglob("ExampleQueryResponse.java")).read_text(
            encoding="utf-8"
        )
        self.assertIn("private BigDecimal decimalValue;", response)
        self.assertIn("private List<BigDecimal> arrayValue;", response)
        self.assertIn("private Map<String, Object> objectValue;", response)
        self.assertIn("private byte[] binaryValue;", response)

    def test_business_logic_in_empty_stub_is_rejected(self) -> None:
        project = self.generated_project()
        manager = next(project.rglob("ExampleQueryManager.java"))
        source = manager.read_text(encoding="utf-8")
        manager.write_text(
            source.replace(
                "        // TODO(人工业务)",
                "        // TODO(人工业务)\n        context.getResponse();",
            ),
            encoding="utf-8",
        )

        report = validate_project(IR_PATH, project)
        self.assertIn("business_stubs", failed_check_ids(report))
        self.assertIn("STUB_NOT_EMPTY", issue_codes(report, "business_stubs"))

    def test_message_envelope_populates_head_base_classes_and_codec(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        ir["transactions"][0]["entryType"] = "SOCKET"
        communication = ir["communications"][0]
        communication["entryType"] = "SOCKET"
        communication["messageFormat"] = "XML"
        communication["routingStrategy"] = "TRANSACTION_CODE"
        communication.pop("http")
        communication["socket"] = {
            "framing": "LENGTH_PREFIXED",
            "lengthHeaderBytes": 4,
            "transactionCodeField": "transactionCode",
        }
        request_head = dict(ir["fieldTables"][0]["requestFields"][0])
        request_head["name"] = "TxCode"
        response_head = dict(ir["fieldTables"][0]["responseFields"][0])
        response_head["name"] = "RtnAmt"
        response_head["description"] = "返回金额"
        response_head["type"] = {
            "documentType": "金额",
            "targetType": "DECIMAL",
            "precision": 16,
            "scale": 2,
        }
        ir["messageEnvelopes"] = [
            {
                "envelopeId": "COMMON_MESSAGE_ENVELOPE",
                "messageFormat": "XML",
                "appliesToTransactionCodes": [
                    transaction["transactionCode"]
                    for transaction in ir["transactions"]
                ],
                "wrapper": {
                    "rootElement": "MSG",
                    "headElement": "HEADER",
                    "bodyElement": "BODY",
                    "fieldElement": "FIELD",
                    "listElement": "FIELD-LIST",
                    "nameAttribute": "name",
                },
                "requestHeadFields": [request_head],
                "responseHeadFields": [response_head],
            }
        ]
        ir_path = self.temp_path / "envelope-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.temp_path / "envelope-project"

        generate_project(ir_path, project)

        request_base = next(project.rglob("BaseRequest.java"))
        response_base = next(project.rglob("BaseResponse.java"))
        codec = next(project.rglob("XmlMessageCodec.java"))
        self.assertIn(" TxCode;", request_base.read_text(encoding="utf-8"))
        response_source = response_base.read_text(encoding="utf-8")
        self.assertIn("import java.math.BigDecimal;", response_source)
        self.assertIn(" BigDecimal RtnAmt;", response_source)
        codec_source = codec.read_text(encoding="utf-8")
        for expected in (
            'ROOT_ELEMENT = "MSG"',
            'HEAD_ELEMENT = "HEADER"',
            'BODY_ELEMENT = "BODY"',
            'TRANSACTION_CODE_FIELD = "TxCode"',
        ):
            self.assertIn(expected, codec_source)

        self.assertTrue(validate_project(ir_path, project)["passed"])

    def test_suspected_key_literal_is_rejected(self) -> None:
        project = self.generated_project()
        config = next(project.rglob("GeneratedCryptoPolicies.java"))
        source = config.read_text(encoding="utf-8")
        config.write_text(
            source.rsplit("}", 1)[0]
            + '    private static final String KEY = "0123456789abcdef0123456789abcdef";\n}\n',
            encoding="utf-8",
        )

        report = validate_project(IR_PATH, project)
        self.assertIn("key_literals", failed_check_ids(report))
        self.assertIn("HEX_KEY_LITERAL", issue_codes(report, "key_literals"))

    def test_unquoted_base64_resource_literal_is_rejected(self) -> None:
        project = self.generated_project()
        resource = (
            project
            / "gjjadapter-service-impl"
            / "src/main/resources/application.properties"
        )
        resource.parent.mkdir(parents=True, exist_ok=True)
        resource.write_text(
            "key=U3VzcGVjdGVkS2V5TWF0ZXJpYWxGb3JWYWxpZGF0b3JUZXN0MTIzNDU2Nzg5MA==\n",
            encoding="utf-8",
        )

        report = validate_project(IR_PATH, project)
        self.assertIn("key_literals", failed_check_ids(report))
        self.assertIn("BASE64_KEY_LITERAL", issue_codes(report, "key_literals"))

    def test_extra_dto_field_is_rejected(self) -> None:
        project = self.generated_project()
        request = next(project.rglob("ExampleQueryRequest.java"))
        source = request.read_text(encoding="utf-8")
        request.write_text(
            source.rsplit("}", 1)[0] + "    private String unexpectedField;\n}\n",
            encoding="utf-8",
        )

        report = validate_project(IR_PATH, project)
        self.assertIn("ir_landing", failed_check_ids(report))
        self.assertIn("REQUEST_FIELDS_MISMATCH", issue_codes(report, "ir_landing"))

    def test_changed_code_value_is_rejected(self) -> None:
        project = self.generated_project()
        code_enum = next(project.rglob("GeneratedCodeEnum.java"))
        source = code_enum.read_text(encoding="utf-8")
        code_enum.write_text(
            source.replace(
                'CODE_A("A"',
                'CODE_A("X"',
            ),
            encoding="utf-8",
        )

        report = validate_project(IR_PATH, project)
        self.assertIn("ir_landing", failed_check_ids(report))
        self.assertIn("CODE_VALUES_MISMATCH", issue_codes(report, "ir_landing"))

    def test_compile_error_has_structured_diagnostics(self) -> None:
        project = self.generated_project()
        source_path = next(project.rglob("TransactionCodes.java"))
        source = source_path.read_text(encoding="utf-8")
        source_path.write_text(
            source.rsplit("}", 1)[0] + "    this is not valid Java;\n}\n",
            encoding="utf-8",
        )

        report = validate_project(IR_PATH, project)
        self.assertIn("compile", failed_check_ids(report))
        self.assertIn("JAVAC_FAILED", issue_codes(report, "compile"))
        compile_check = next(
            item for item in report["checks"] if item["id"] == "compile"
        )
        self.assertTrue(compile_check["details"]["diagnostics"])


if __name__ == "__main__":
    unittest.main()
