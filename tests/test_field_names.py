from __future__ import annotations

import json
import unittest
from pathlib import Path

from ir_engine.common import is_java_identifier
from ir_pipeline.decision import decide_complete_ir
from ir_pipeline.field_names import (
    build_field_name_mapping,
    static_java_field_name,
    to_lower_camel,
)
from ir_pipeline.validation import validate_complete_ir

ROOT = Path(__file__).resolve().parents[1]

REPORTED_FIELDS = [
    "日期",
    "交易机构号",
    "批量编号",
    "类别",
    "类型",
    "币种",
    "钞汇",
    "总笔数",
    "总金额",
    "成功笔数",
    "成功金额",
    "失败笔数",
    "失败金额",
    "摘要",
    "序号",
    "金额",
    "付方账号",
    "付方户名",
    "付方余额",
    "收方账号",
    "收方户名",
    "收方余额",
    "响应码",
    "响应信息",
    "主机日期",
    "主机流水号",
    "回执编号",
    "银行扩展",
    "循环开始",
    "循环结束",
]


def _field(name: str, description: str = "") -> dict[str, object]:
    return {
        "name": name,
        "description": description or name,
        "type": {"documentType": "C", "targetType": "STRING"},
        "required": True,
    }


def _partial(fields: list[dict[str, object]]) -> dict[str, object]:
    return {
        "fieldTables": [
            {
                "transactionCode": "BDC108",
                "requestFields": fields,
                "responseFields": [],
            }
        ]
    }


class FieldNameMappingTests(unittest.TestCase):
    def test_reported_chinese_fields_become_legal_java_names(self) -> None:
        mapped, report = build_field_name_mapping(
            _partial([_field(name) for name in REPORTED_FIELDS])
        )

        fields = mapped["fieldTables"][0]["requestFields"]
        names = [field["name"] for field in fields]
        self.assertTrue(all(is_java_identifier(name) for name in names))
        self.assertTrue(all(name.isascii() for name in names))
        self.assertEqual(len(REPORTED_FIELDS), report["mappingCount"])
        self.assertEqual(0, report["bySource"]["fallback"])
        mapping = {item["original"]: item["javaName"] for item in report["mappings"]}
        self.assertEqual("date", mapping["日期"])
        self.assertEqual("transactionOrgNo", mapping["交易机构号"])
        self.assertEqual("loopStart", mapping["循环开始"])
        self.assertEqual("loopEnd", mapping["循环结束"])

    def test_english_identifiers_are_lower_camel(self) -> None:
        self.assertEqual(("batchNo", "english"), static_java_field_name("BatchNo"))
        self.assertEqual(("fileList", "english"), static_java_field_name("FILE_LIST"))
        self.assertEqual(("body", "english"), static_java_field_name("BODY"))
        self.assertEqual(("rbk1", "english"), static_java_field_name("Rbk1"))

    def test_reserved_fields_are_numbered(self) -> None:
        self.assertEqual(
            ("reservedField1", "builtin"), static_java_field_name("备用字段1")
        )
        self.assertEqual(
            ("reservedField12", "builtin"), static_java_field_name("备用字段（12）")
        )

    def test_conflicting_names_get_suffix(self) -> None:
        mapped, _report = build_field_name_mapping(
            _partial([_field("日期"), _field("日期")])
        )

        names = [
            field["name"] for field in mapped["fieldTables"][0]["requestFields"]
        ]
        self.assertEqual(["date", "date2"], names)

    def test_subfields_are_mapped_recursively(self) -> None:
        parent = _field("摘要")
        parent["type"] = {"documentType": "OBJECT", "targetType": "OBJECT"}
        parent["subFields"] = [_field("日期")]

        mapped, _report = build_field_name_mapping(_partial([parent]))

        parent_mapped = mapped["fieldTables"][0]["requestFields"][0]
        self.assertEqual("summary", parent_mapped["name"])
        self.assertEqual("date", parent_mapped["subFields"][0]["name"])

    def test_unknown_field_uses_llm_translation(self) -> None:
        prompts: list[list[dict[str, str]]] = []

        def fake_llm(messages: list[dict[str, str]]) -> dict[str, object]:
            prompts.append(messages)
            return {
                "mappings": [
                    {"field": "公积金账号", "javaName": "housingFundAccountNo"}
                ]
            }

        mapped, report = build_field_name_mapping(
            _partial([_field("公积金账号", "公积金账号")]),
            llm_callable=fake_llm,
        )

        field = mapped["fieldTables"][0]["requestFields"][0]
        self.assertEqual("housingFundAccountNo", field["name"])
        self.assertEqual(1, report["bySource"]["llm"])
        self.assertEqual(0, report["bySource"]["fallback"])
        self.assertEqual(1, len(prompts))

    def test_llm_failure_falls_back_to_placeholder(self) -> None:
        def broken_llm(_messages: list[dict[str, str]]) -> dict[str, object]:
            raise RuntimeError("provider down")

        mapped, report = build_field_name_mapping(
            _partial([_field("未知业务字段")]),
            llm_callable=broken_llm,
            max_attempts=2,
        )

        field = mapped["fieldTables"][0]["requestFields"][0]
        self.assertTrue(is_java_identifier(field["name"]))
        self.assertTrue(field["name"].startswith("unknownField"))
        self.assertEqual(1, report["bySource"]["fallback"])
        self.assertEqual(2, report["llmAttempts"])
        self.assertIn("provider down", report["llmError"])

    def test_invalid_llm_names_are_rejected(self) -> None:
        def bad_llm(_messages: list[dict[str, str]]) -> dict[str, object]:
            return {"mappings": [{"field": "未知业务字段", "javaName": "中文名"}]}

        mapped, report = build_field_name_mapping(
            _partial([_field("未知业务字段")]),
            llm_callable=bad_llm,
            max_attempts=1,
        )

        field = mapped["fieldTables"][0]["requestFields"][0]
        self.assertTrue(is_java_identifier(field["name"]))
        self.assertEqual(1, report["bySource"]["fallback"])
        self.assertIsNotNone(report["llmError"])

    def test_to_lower_camel_keeps_ascii_names_only(self) -> None:
        self.assertEqual("batchNo", to_lower_camel("BatchNo"))
        self.assertEqual("fileList", to_lower_camel("FILE_LIST"))
        self.assertIsNone(to_lower_camel("日期"))
        self.assertIsNone(to_lower_camel("字段Name"))


class DecisionIntegrationTests(unittest.TestCase):
    def test_decide_complete_ir_maps_chinese_field_names(self) -> None:
        partial = json.loads(
            (ROOT / "ir" / "example-ir.json").read_text(encoding="utf-8")
        )
        partial.pop("generationDecisions", None)
        partial["fieldTables"][0]["requestFields"][0]["name"] = "日期"

        result = decide_complete_ir(partial)

        field = result.ir["fieldTables"][0]["requestFields"][0]
        self.assertEqual("date", field["name"])
        self.assertEqual([], validate_complete_ir(result.ir))
        self.assertGreaterEqual(result.report["fieldNameMappingCount"], 1)
        self.assertIn("builtin", result.report["fieldNameMappingSources"])


if __name__ == "__main__":
    unittest.main()