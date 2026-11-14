import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ir_engine.common import IRValidationError, validate_and_load_ir
from ir_engine.generator import generate_project
from ir_engine.validator import check_ir_landing
from core.docparse import ParsedTable
from ir_pipeline.document import DocumentEvidence
from ir_pipeline.extractor import (
    _build_field_tree,
    _field_level_and_name,
    _normalize_field_table,
    _structured_field_tables,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_IR = ROOT / "ir" / "example-ir.json"


def nested_field() -> dict:
    return {
        "name": "data",
        "description": "业务数据",
        "type": {"documentType": "Object", "targetType": "OBJECT"},
        "required": True,
        "subFields": [
            {
                "name": "customerName",
                "description": "客户姓名",
                "type": {"documentType": "String", "targetType": "STRING"},
                "required": True,
            },
            {
                "name": "items",
                "description": "明细列表",
                "type": {
                    "documentType": "Array",
                    "targetType": "ARRAY",
                    "itemType": "OBJECT",
                },
                "required": False,
                "subFields": [
                    {
                        "name": "itemCode",
                        "description": "条目编码",
                        "type": {"documentType": "String", "targetType": "STRING"},
                        "required": True,
                    }
                ],
            },
        ],
    }


def nested_ir() -> dict:
    ir = json.loads(EXAMPLE_IR.read_text(encoding="utf-8"))
    ir["fieldTables"][0]["requestFields"][0] = copy.deepcopy(nested_field())
    return ir


class NestingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="nested-fields-test-")
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_ir(self, ir: dict) -> Path:
        path = self.root / "ir.json"
        path.write_text(json.dumps(ir, ensure_ascii=False), encoding="utf-8")
        return path

    def plain_project(self, ir: dict) -> Path:
        for transaction in ir["transactions"]:
            transaction["entryType"] = "SOCKET"
        for binding in ir["communications"]:
            binding["entryType"] = "SOCKET"
            binding["routingStrategy"] = "TRANSACTION_CODE"
            binding.pop("http", None)
            binding["socket"] = {
                "framing": "LENGTH_PREFIXED",
                "lengthHeaderBytes": 4,
                "transactionCodeField": "transactionCode",
            }
        project = self.root / "project"
        generate_project(self.write_ir(ir), project)
        return project

    def test_schema_accepts_recursive_sub_fields(self) -> None:
        validate_and_load_ir(self.write_ir(nested_ir()))

    def test_scalar_parent_cannot_declare_sub_fields(self) -> None:
        ir = nested_ir()
        ir["fieldTables"][0]["requestFields"][0]["type"] = {
            "documentType": "String",
            "targetType": "STRING",
        }
        with self.assertRaises(IRValidationError):
            validate_and_load_ir(self.write_ir(ir))

    def test_nesting_depth_is_limited(self) -> None:
        ir = nested_ir()
        current = ir["fieldTables"][0]["requestFields"][0]
        for index in range(7):
            child = {
                "name": f"level{index}",
                "description": f"第 {index} 层",
                "type": {"documentType": "Object", "targetType": "OBJECT"},
                "required": False,
            }
            current["subFields"] = [child]
            current = child
        with self.assertRaises(IRValidationError):
            validate_and_load_ir(self.write_ir(ir))

    def test_normalize_keeps_nested_tree(self) -> None:
        normalized = _normalize_field_table(
            {
                "transactionCode": "ZJSZ001",
                "requestFields": [
                    {
                        "name": "data",
                        "description": "业务数据",
                        "type": {"documentType": "Object"},
                        "required": True,
                        "subFields": [
                            {
                                "name": "customerName",
                                "description": "客户姓名",
                                "type": {"documentType": "String"},
                                "required": True,
                            }
                        ],
                    }
                ],
                "responseFields": [],
            }
        )
        parent = normalized["requestFields"][0]
        self.assertEqual(parent["type"]["targetType"], "OBJECT")
        self.assertEqual(parent["subFields"][0]["name"], "customerName")
        self.assertEqual(parent["subFields"][0]["type"]["targetType"], "STRING")

    def test_normalize_rejects_nested_scalar(self) -> None:
        with self.assertRaises(ValueError):
            _normalize_field_table(
                {
                    "transactionCode": "ZJSZ001",
                    "requestFields": [
                        {
                            "name": "data",
                            "description": "业务数据",
                            "type": {"documentType": "String"},
                            "required": True,
                            "subFields": [
                                {
                                    "name": "customerName",
                                    "description": "客户姓名",
                                    "type": {"documentType": "String"},
                                    "required": True,
                                }
                            ],
                        }
                    ],
                    "responseFields": [],
                }
            )

    def test_level_detection_from_document_prefixes(self) -> None:
        cases = (
            ("data", (0, "data")),
            ("...data", (1, "data")),
            ("......items", (2, "items")),
            ("    customerName", (2, "customerName")),
            ("├─ itemCode", (1, "itemCode")),
        )
        for raw, expected in cases:
            self.assertEqual(_field_level_and_name(raw), expected)

    def test_field_tree_lifts_parent_to_object(self) -> None:
        parent = {
            "name": "data",
            "description": "业务数据",
            "type": {"documentType": "String", "targetType": "STRING"},
            "required": True,
        }
        child = {
            "name": "customerName",
            "description": "客户姓名",
            "type": {"documentType": "String", "targetType": "STRING"},
            "required": True,
        }
        roots = _build_field_tree([(0, parent), (1, child)])
        self.assertEqual(roots, [parent])
        self.assertEqual(parent["type"]["targetType"], "OBJECT")
        self.assertEqual(parent["subFields"], [child])

    def test_structured_rows_rebuild_nested_tree(self) -> None:
        evidence = DocumentEvidence(
            source_name="nested.docx",
            source_path="nested.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[
                {
                    "tableIndex": 0,
                    "title": "请求内容",
                    "transactionCode": "ZJSZ001",
                    "direction": "request",
                    "headers": ["字段名称", "数据类型", "中文描述", "是否必须"],
                    "rows": [
                        {
                            "字段名称": "data",
                            "数据类型": "Object",
                            "中文描述": "业务数据",
                            "是否必须": "M",
                        },
                        {
                            "字段名称": "...customerName",
                            "数据类型": "String",
                            "中文描述": "客户姓名",
                            "是否必须": "M",
                        },
                        {
                            "字段名称": "......itemCode",
                            "数据类型": "String",
                            "中文描述": "条目编码",
                            "是否必须": "N",
                        },
                    ],
                }
            ],
            code_tables=[],
            samples=[],
            redaction_count=0,
        )
        tables = _structured_field_tables(evidence, ["ZJSZ001"], {})
        parent = tables[0]["requestFields"][0]
        self.assertEqual(parent["name"], "data")
        self.assertEqual(parent["type"]["targetType"], "OBJECT")
        self.assertEqual(parent["subFields"][0]["name"], "customerName")
        self.assertEqual(parent["subFields"][0]["type"]["targetType"], "OBJECT")
        self.assertEqual(
            parent["subFields"][0]["subFields"][0]["name"], "itemCode"
        )

    def test_records_preserve_two_name_columns(self) -> None:
        table = ParsedTable(
            index=0,
            kind="field",
            title="",
            interface_code="query",
            direction="response",
            headers=["字段名称", "字段名称", "中文描述"],
            rows=[["xmList（项目记录 List<>）", "uuid", "主键"]],
            sample_field_names=[],
            row_directions=["response"],
        )
        record = table.records()[0]
        self.assertEqual(record["字段名称"], "xmList（项目记录 List<>）")
        self.assertEqual(record["字段名称#2"], "uuid")

    def test_two_column_table_builds_list_of_objects(self) -> None:
        evidence = DocumentEvidence(
            source_name="two-column.docx",
            source_path="two-column.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[
                {
                    "tableIndex": 5,
                    "title": "query 应答内容",
                    "transactionCode": "query",
                    "direction": "response",
                    "headers": [
                        "字段名称",
                        "字段名称",
                        "中文描述",
                        "数据类型",
                        "是否必须",
                    ],
                    "rows": [
                        {
                            "字段名称": "status",
                            "中文描述": "状态",
                            "数据类型": "int",
                            "是否必须": "是",
                        },
                        {
                            "字段名称": "xmList（项目记录 List<>）",
                            "字段名称#2": "uuid",
                            "中文描述": "主键",
                            "数据类型": "string",
                            "是否必须": "是",
                        },
                        {
                            "字段名称": "",
                            "字段名称#2": "xmbh",
                            "中文描述": "项目编号",
                            "数据类型": "string",
                            "是否必须": "是",
                        },
                    ],
                }
            ],
            code_tables=[],
            samples=[],
            redaction_count=0,
        )
        tables = _structured_field_tables(evidence, ["query"], {})
        fields = tables[0]["responseFields"]
        self.assertEqual(fields[0]["name"], "status")
        parent = fields[1]
        self.assertEqual(parent["name"], "xmList")
        self.assertEqual(parent["type"]["targetType"], "ARRAY")
        self.assertEqual(parent["type"]["itemType"], "OBJECT")
        self.assertEqual(
            [child["name"] for child in parent["subFields"]],
            ["uuid", "xmbh"],
        )

    def test_cross_table_data_reference_becomes_object(self) -> None:
        evidence = DocumentEvidence(
            source_name="cross-table.docx",
            source_path="cross-table.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[
                {
                    "tableIndex": 2,
                    "title": "query 请求内容",
                    "transactionCode": "query",
                    "direction": "request",
                    "rows": [
                        {
                            "字段名称": "data",
                            "中文描述": "具体字段描述见 2.2.1",
                            "数据类型": "—",
                            "是否必须": "是",
                        }
                    ],
                },
                {
                    "tableIndex": 3,
                    "title": "query 请求内容",
                    "transactionCode": "query",
                    "direction": "request",
                    "rows": [
                        {
                            "字段名称": "cxmsbj",
                            "中文描述": "查询模式标记",
                            "数据类型": "int",
                            "是否必须": "是",
                        }
                    ],
                },
            ],
            code_tables=[],
            samples=[],
            redaction_count=0,
        )
        tables = _structured_field_tables(evidence, ["query"], {})
        fields = tables[0]["requestFields"]
        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0]["name"], "data")
        self.assertEqual(fields[0]["type"]["targetType"], "OBJECT")
        self.assertEqual(fields[0]["subFields"][0]["name"], "cxmsbj")

    def test_generation_emits_separate_nested_dto_classes(self) -> None:
        project = self.plain_project(nested_ir())
        api_module = next(
            path for path in project.iterdir() if path.name.endswith("-service-api")
        )
        java_root = api_module / "src/main/java"
        source = next(java_root.rglob("ExampleQueryRequest.java")).read_text(
            encoding="utf-8"
        )
        self.assertIn("private ExampleQueryRequestDataDto data;", source)
        self.assertNotIn("public static class", source)
        data_path = next(java_root.rglob("ExampleQueryRequestDataDto.java"))
        data_source = data_path.read_text(encoding="utf-8")
        self.assertIn("public class ExampleQueryRequestDataDto {", data_source)
        self.assertNotIn("static class", data_source)
        self.assertIn(
            "private List<ExampleQueryRequestDataDtoItemsDto> items;", data_source
        )
        items_path = next(
            java_root.rglob("ExampleQueryRequestDataDtoItemsDto.java")
        )
        items_source = items_path.read_text(encoding="utf-8")
        self.assertIn(
            "public class ExampleQueryRequestDataDtoItemsDto {", items_source
        )
        self.assertNotIn("static class", items_source)

    def test_edit_form_keeps_nested_sub_fields(self) -> None:
        from webapp.confirmation_forms import apply_field_form

        partial_ir = {
            "transactions": [
                {
                    "transactionCode": "ZJSZ001",
                    "transactionName": "测试交易",
                    "entryType": "HTTP",
                }
            ],
            "fieldTables": [
                {
                    "transactionCode": "ZJSZ001",
                    "requestFields": [copy.deepcopy(nested_field())],
                    "responseFields": [],
                }
            ],
        }
        updated = apply_field_form(
            partial_ir,
            "ZJSZ001",
            "REQUEST",
            "data",
            "业务数据（修改）",
            "Object",
            "OBJECT",
            True,
        )
        field = updated["fieldTables"][0]["requestFields"][0]
        self.assertEqual(field["description"], "业务数据（修改）")
        self.assertEqual(len(field["subFields"]), 2)

    def test_validator_accepts_untampered_nested_dto(self) -> None:
        ir = nested_ir()
        project = self.plain_project(ir)
        report = check_ir_landing(project, ir)
        codes = {issue["code"] for issue in report["issues"]}
        self.assertNotIn("REQUEST_FIELDS_MISMATCH", codes)
        self.assertNotIn("NESTED_FIELDS_MISMATCH", codes)

    def test_validator_rejects_tampered_nested_field(self) -> None:
        ir = nested_ir()
        project = self.plain_project(ir)
        api_module = next(
            path for path in project.iterdir() if path.name.endswith("-service-api")
        )
        java_root = api_module / "src/main/java"
        nested_path = next(java_root.rglob("ExampleQueryRequestDataDto.java"))
        source = nested_path.read_text(encoding="utf-8")
        nested_path.write_text(
            source.replace("private String customerName;", "private String renamed;"),
            encoding="utf-8",
        )
        report = check_ir_landing(project, ir)
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("NESTED_FIELDS_MISMATCH", codes)

    @unittest.skipUnless(shutil.which("javac"), "javac is required")
    def test_generated_nested_dto_compiles(self) -> None:
        project = self.plain_project(nested_ir())
        api_module = next(
            path for path in project.iterdir() if path.name.endswith("-service-api")
        )
        java_files = list(api_module.glob("src/main/java/**/*.java"))
        output = self.root / "classes"
        output.mkdir()
        completed = subprocess.run(
            [
                "javac",
                "-source",
                "1.8",
                "-target",
                "1.8",
                "-encoding",
                "UTF-8",
                "-d",
                str(output),
                *map(str, java_files),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()