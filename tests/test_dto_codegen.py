from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (  # noqa: E402
    extract_dto_fields,
    generate_dto_from_document,
    generate_java_dto,
    parse_docx,
    validate_dto_structure,
)


class JavaDtoCodegenTests(unittest.TestCase):
    DOCUMENT = ROOT / "公积金冲还商业贷款接口文档(4).docx"

    @classmethod
    def setUpClass(cls):
        cls.table = parse_docx(cls.DOCUMENT).table_by_index(2)

    def _fake_fields(self):
        fields = []
        for row in self.table.records():
            name = row["字段名称"].lstrip("…")
            if name == "XingMing":
                name = "xingming"
            fields.append(
                {
                    "name": name,
                    "desc": row["中文描述"],
                    "type": row["数据类型"],
                    "required": row["是否必须"] == "M",
                    "note": row["备注"],
                }
            )
        return fields

    def test_llm_extraction_strips_think_and_restores_original_case(self):
        raw = "<think>抽取思考</think>\n" + json.dumps(
            self._fake_fields(), ensure_ascii=False
        )

        extraction = extract_dto_fields(self.table, llm_callable=lambda _messages: raw)

        self.assertIsNone(extraction.parse_error)
        self.assertEqual(24, len(extraction.fields))
        self.assertEqual("DATA", extraction.fields[7].name)
        self.assertEqual("XingMing", extraction.fields[8].name)
        self.assertIn("恢复为文档原始大小写", extraction.warnings[0])
        self.assertNotIn("<think>", extraction.cleaned_response)

        messages = []

        def capture(prompt_messages):
            messages.extend(prompt_messages)
            return self._fake_fields()

        extract_dto_fields(self.table, llm_callable=capture)
        self.assertIn("原始大小写", messages[0]["content"])
        self.assertIn("只输出一个 JSON 数组", messages[0]["content"])

    def test_template_maps_types_and_imports_only_used_classes(self):
        extraction = extract_dto_fields(
            self.table, llm_callable=lambda _messages: self._fake_fields()
        )
        generated = generate_java_dto(extraction.fields, class_name="Zjsz001RequestDto")

        self.assertIn("import java.math.BigDecimal;", generated.code)
        self.assertIn("import java.time.LocalDate;", generated.code)
        self.assertIn("import lombok.Data;", generated.code)
        self.assertNotIn("LocalDateTime", generated.code)
        self.assertIn("@Data\npublic class Zjsz001RequestDto", generated.code)
        self.assertIn("private String ZXBH;", generated.code)
        self.assertIn("<p>长度：15</p>", generated.code)
        self.assertIn("private BigDecimal FWZJ;", generated.code)
        self.assertIn("private LocalDate JKFFR;", generated.code)
        self.assertIn("<p>是否必填：否</p>", generated.code)

    def test_extraction_parse_failure_retains_raw_model_output(self):
        raw = "<think>思考过程</think>\n这不是 JSON"

        extraction = extract_dto_fields(self.table, llm_callable=lambda _messages: raw)

        self.assertIsNotNone(extraction.parse_error)
        self.assertEqual(raw, extraction.raw_response)
        self.assertEqual("这不是 JSON", extraction.cleaned_response)
        self.assertEqual([], extraction.fields)

    def test_document_workflow_validates_real_json_samples(self):
        result = generate_dto_from_document(
            self.DOCUMENT,
            table_index=2,
            class_name="Zjsz001RequestDto",
            llm_callable=lambda _messages: self._fake_fields(),
        )

        self.assertEqual("ok", result.status)
        self.assertIsNotNone(result.dto)
        self.assertIsNotNone(result.validation)
        self.assertTrue(result.validation.passed)
        self.assertEqual(23, result.validation.total)
        self.assertEqual(23, result.validation.matched)
        self.assertEqual(1.0, result.validation.pass_rate)
        self.assertEqual([], result.validation.unmatched_sample_fields)

    def test_validation_reports_case_sensitive_unmatched_fields(self):
        validation = validate_dto_structure(
            [
                {
                    "name": "XingMing",
                    "desc": "",
                    "type": "Char(10)",
                    "required": True,
                    "note": "",
                }
            ],
            ["XingMing", "DKD", "xingming"],
        )

        self.assertFalse(validation.passed)
        self.assertEqual(1 / 3, validation.pass_rate)
        self.assertEqual(["DKD", "xingming"], validation.unmatched_sample_fields)


if __name__ == "__main__":
    unittest.main()
