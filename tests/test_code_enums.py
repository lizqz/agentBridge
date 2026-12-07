import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import generate_project
from ir_engine.naming import meaning_slug
from ir_pipeline.document import DocumentEvidence
from ir_pipeline.extractor import _parse_enum_values, _structured_enum_code_tables

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_IR = ROOT / "ir" / "example-ir.json"


def evidence_with_rows(rows: list[dict[str, str]]) -> DocumentEvidence:
    return DocumentEvidence(
        source_name="enum.docx",
        source_path="enum.docx",
        text="",
        paragraphs=[],
        fragments=[],
        tables=[],
        field_tables=[
            {
                "tableIndex": 0,
                "title": "query 应答内容",
                "transactionCode": "query",
                "direction": "response",
                "headers": ["字段名称", "中文描述", "数据类型", "备注"],
                "rows": rows,
            }
        ],
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


def response_table(note: str, field_name: str = "status") -> dict:
    return {
        "transactionCode": "query",
        "requestFields": [],
        "responseFields": [
            {
                "name": field_name,
                "description": "返回代码",
                "type": {"documentType": "int", "targetType": "INTEGER"},
                "required": True,
                "note": note,
            }
        ],
    }


class CodeEnumTests(unittest.TestCase):
    def test_parse_enum_values(self) -> None:
        values = _parse_enum_values("0-调用成功；1001-用户信息校验异常")
        self.assertEqual(
            values,
            [
                {"code": "0", "meaning": "调用成功"},
                {"code": "1001", "meaning": "用户信息校验异常"},
            ],
        )

    def test_parse_enum_values_with_comma_separator(self) -> None:
        # 文档原文：单元格内换行会被清洗成空格，码值与含义之间用逗号分隔。
        values = _parse_enum_values(
            "00，  表示有记录 01，  此人无贷款信息 02，  其他"
        )
        self.assertEqual(
            values,
            [
                {"code": "00", "meaning": "有记录"},
                {"code": "01", "meaning": "此人无贷款信息"},
                {"code": "02", "meaning": "其他"},
            ],
        )

    def test_chinese_field_names_get_distinct_dimensions_from_document_name(self) -> None:
        fields = [
            {
                "name": "错误码",
                "documentName": "SXYXX",
                "description": "错误码",
                "type": {"documentType": "Char(2)", "targetType": "STRING"},
                "required": False,
                "note": "00，  表示有记录 01，  此人无贷款信息 02，  其他",
            },
            {
                "name": "贷款状态",
                "documentName": "BZ13",
                "description": "贷款状态",
                "type": {"documentType": "Char(1)", "targetType": "STRING"},
                "required": False,
                "note": "0-正常；1-结清；2-欠还；9-无效",
            },
        ]
        table = {
            "transactionCode": "query",
            "requestFields": [],
            "responseFields": fields,
        }

        code_tables = _structured_enum_code_tables(
            [table], evidence_with_rows([])
        )

        self.assertEqual(
            ["QUERY_SXYXX", "QUERY_BZ13"],
            [item["dimensionName"] for item in code_tables],
        )
        self.assertEqual("QUERY_SXYXX", fields[0]["codeDimension"])
        self.assertEqual("QUERY_BZ13", fields[1]["codeDimension"])
        self.assertEqual(
            ["00", "01", "02"], [value["code"] for value in code_tables[0]["values"]]
        )

    def test_meaning_slug_maps_common_return_codes(self) -> None:
        self.assertEqual(meaning_slug("调用成功"), "SUCCESS")
        self.assertEqual(meaning_slug("查询失败"), "FAILED")
        self.assertEqual(meaning_slug("TOKEN 已过期，请重新获取"), "TOKEN_EXPIRED")
        self.assertEqual(meaning_slug("无权限访问，请申请权限"), "ACCESS_DENIED")
        self.assertEqual(
            meaning_slug("银行端访问 IP 地址异常"), "BANK_IP_ACCESS_ERROR"
        )
        self.assertEqual(
            meaning_slug("验证 TOKEN 时访问权限服务器异常"),
            "TOKEN_AUTH_SERVER_ERROR",
        )
        self.assertIsNone(meaning_slug("示例类别甲"))

    def test_enum_from_note_creates_code_table(self) -> None:
        table = response_table("0-查询成功；1-查询失败；2-银行端访问 IP 地址异常")
        evidence = evidence_with_rows(
            [
                {
                    "字段名称": "status",
                    "中文描述": "返回代码",
                    "数据类型": "int",
                    "备注": "int 型",
                }
            ]
        )
        code_tables = _structured_enum_code_tables([table], evidence)
        self.assertEqual(len(code_tables), 1)
        self.assertEqual(code_tables[0]["dimensionName"], "QUERY_STATUS")
        self.assertEqual(code_tables[0]["codeSetRole"], "TARGET")
        self.assertEqual(code_tables[0]["scope"], "TRANSACTION")
        self.assertEqual(code_tables[0]["transactionCodes"], ["query"])
        self.assertEqual(
            [value["code"] for value in code_tables[0]["values"]],
            ["0", "1", "2"],
        )
        self.assertEqual(
            table["responseFields"][0]["codeDimension"], "QUERY_STATUS"
        )

    def test_enum_from_raw_row_when_columns_are_misaligned(self) -> None:
        table = response_table("int 型")
        evidence = evidence_with_rows(
            [
                {
                    "字段名称": "status",
                    "中文描述": "返回代码",
                    "数据类型": (
                        "0-查询成功；1-查询失败；2-银行端访问 IP 地址异常；"
                        "3-验证 TOKEN 时访问权限服务器异常"
                    ),
                    "备注": "int 型",
                }
            ]
        )
        code_tables = _structured_enum_code_tables([table], evidence)
        self.assertEqual(len(code_tables), 1)
        self.assertEqual(
            [value["meaning"] for value in code_tables[0]["values"]],
            [
                "查询成功",
                "查询失败",
                "银行端访问 IP 地址异常",
                "验证 TOKEN 时访问权限服务器异常",
            ],
        )

    def test_generation_emits_enum_and_constants(self) -> None:
        ir = json.loads(EXAMPLE_IR.read_text(encoding="utf-8"))
        transaction_code = ir["fieldTables"][0]["transactionCode"]
        field = ir["fieldTables"][0]["responseFields"][0]
        field["codeDimension"] = "QUERY_STATUS"
        ir["codeTables"] = list(ir.get("codeTables", [])) + [
            {
                "codeSetId": "query_status",
                "dimensionName": "QUERY_STATUS",
                "dimensionDescription": "query status 返回码",
                "codeSetRole": "TARGET",
                "scope": "TRANSACTION",
                "transactionCodes": [transaction_code],
                "values": [
                    {"code": "0", "meaning": "查询成功"},
                    {"code": "1", "meaning": "查询失败"},
                ],
            }
        ]
        ir_path = Path(tempfile.mkdtemp(prefix="enum-ir-")) / "ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False), encoding="utf-8"
        )
        project = ir_path.parent / "project"
        generate_project(ir_path, project)
        enum_path = next(project.rglob("GeneratedCodeEnum.java"))
        enum_source = enum_path.read_text(encoding="utf-8")
        self.assertIn("/constant/GeneratedCodeEnum.java", enum_path.as_posix())
        self.assertFalse(list(project.rglob("utils/codes/*.java")))
        self.assertIn("public final class GeneratedCodeEnum {", enum_source)
        self.assertIn("public enum QueryStatus {", enum_source)
        self.assertIn(
            'public static final String DIMENSION = "QUERY_STATUS";', enum_source
        )
        self.assertIn('SUCCESS("0", "查询成功")', enum_source)
        self.assertIn('FAILED("1", "查询失败")', enum_source)
        self.assertNotIn("QUERY_STATUS_SUCCESS", enum_source)
        self.assertNotIn('\\u67e5\\u8be2\\u6210\\u529f', enum_source)
        self.assertIn("public String getCode()", enum_source)
        self.assertIn("public String getDescription()", enum_source)
        self.assertIn("public static QueryStatus fromCode(String code)", enum_source)
        self.assertIn("public static String descriptionOf(String code)", enum_source)
        self.assertFalse(list(project.rglob("GeneratedCodeConstants.java")))
        self.assertFalse(list(project.rglob("QueryStatusCode.java")))
        self.assertFalse(list(project.rglob("QueryStatusCodeConstants.java")))


if __name__ == "__main__":
    unittest.main()