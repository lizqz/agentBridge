from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_pipeline.document import DocumentEvidence  # noqa: E402
from ir_pipeline.extractor import _field_table_coverage_errors  # noqa: E402


def _row(name: str) -> dict[str, str]:
    return {"字段名称": name, "数据类型": "String", "备注": ""}


def _field(name: str) -> dict[str, object]:
    return {
        "name": name,
        "description": name,
        "type": {"documentType": "String"},
    }


def _evidence(
    field_tables: list[dict[str, object]],
    xml_samples: list[dict[str, object]] | None = None,
) -> DocumentEvidence:
    return DocumentEvidence(
        source_name="coverage.docx",
        source_path="coverage.docx",
        text="",
        paragraphs=[],
        fragments=[],
        tables=[],
        field_tables=field_tables,
        code_tables=[],
        samples=[],
        redaction_count=0,
        xml_samples=xml_samples or [],
    )


def _table(
    code: str,
    direction: str,
    heading: str,
    names: list[str],
) -> dict[str, object]:
    return {
        "transactionCode": code,
        "direction": direction,
        "contextHeading": heading,
        "title": heading,
        "rows": [_row(name) for name in names],
    }


class FieldSetCoverageTests(unittest.TestCase):
    def test_matching_field_sets_pass(self) -> None:
        evidence = _evidence(
            [_table("SECTION_4_1", "request", "4.1. 查询接口", ["身份证"])]
        )
        value = {
            "transactionCode": "SECTION_4_1",
            "requestFields": [_field("身份证")],
            "responseFields": [],
        }
        self.assertEqual([], _field_table_coverage_errors(value, evidence))

    def test_missing_field_is_reported_with_section_and_name(self) -> None:
        evidence = _evidence(
            [_table("SECTION_4_1", "request", "4.1. 查询接口", ["身份证", "姓名"])]
        )
        value = {
            "transactionCode": "SECTION_4_1",
            "requestFields": [_field("身份证")],
            "responseFields": [],
        }
        errors = _field_table_coverage_errors(value, evidence)
        self.assertTrue(any("4.1. 查询接口" in error for error in errors))
        self.assertTrue(any("姓名" in error for error in errors))

    def test_correct_count_but_wrong_section_is_detected(self) -> None:
        evidence = _evidence(
            [
                _table("SECTION_4_1", "request", "4.1. 查询接口", ["身份证"]),
                _table(
                    "SECTION_4_2",
                    "request",
                    "4.2. 还贷接口",
                    ["贷款唯一识别号", "开始时间", "结束时间"],
                ),
            ]
        )
        value = {
            "transactionCode": "SECTION_4_1",
            "requestFields": [
                _field("贷款唯一识别号"),
                _field("开始时间"),
                _field("结束时间"),
            ],
            "responseFields": [],
        }
        errors = _field_table_coverage_errors(value, evidence)
        joined = "\n".join(errors)
        self.assertIn("4.1. 查询接口", joined)
        self.assertIn("4.2. 还贷接口", joined)
        self.assertIn("贷款唯一识别号", joined)
        self.assertIn("数量一致但字段集合不匹配", joined)

    def test_field_swallowed_by_another_transaction_is_detected(self) -> None:
        evidence = _evidence(
            [
                _table("SECTION_4_1", "request", "4.1. 查询接口", ["身份证"]),
                _table(
                    "SECTION_4_2",
                    "request",
                    "4.2. 还贷接口",
                    ["贷款唯一识别号"],
                ),
            ]
        )
        value = {
            "transactionCode": "SECTION_4_1",
            "requestFields": [_field("身份证"), _field("贷款唯一识别号")],
            "responseFields": [],
        }
        errors = _field_table_coverage_errors(value, evidence)
        joined = "\n".join(errors)
        self.assertIn("交易码 SECTION_4_2", joined)
        self.assertIn("贷款唯一识别号", joined)
        self.assertIn("不属于该章节", joined)

    def test_xml_sample_element_must_exist_in_field_table(self) -> None:
        evidence = _evidence(
            [_table("SECTION_4_1", "request", "4.1. 查询接口", ["身份证"])],
            xml_samples=[
                {
                    "interfaceCode": "SECTION_4_1",
                    "contextHeading": "4.1. 查询接口",
                    "root": "ROOT",
                    "elements": ["SBZ1", "UNKNOWN"],
                    "rawText": "<ROOT><SBZ1>身份证号</SBZ1>"
                    "<UNKNOWN>未知字段</UNKNOWN></ROOT>",
                }
            ],
        )
        value = {
            "transactionCode": "SECTION_4_1",
            "requestFields": [_field("身份证号")],
            "responseFields": [],
        }
        errors = _field_table_coverage_errors(value, evidence)
        joined = "\n".join(errors)
        self.assertIn("<UNKNOWN>", joined)
        self.assertIn("未知字段", joined)
        self.assertNotIn("<SBZ1>", joined)


if __name__ == "__main__":
    unittest.main()
