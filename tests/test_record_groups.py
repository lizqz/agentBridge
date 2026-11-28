from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_pipeline.document import DocumentEvidence
from ir_pipeline.extractor import _structured_rows


def _evidence() -> DocumentEvidence:
    return DocumentEvidence(
        source_name="test.docx",
        source_path="test.docx",
        text="",
        paragraphs=[],
        fragments=[],
        tables=[],
        field_tables=[],
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


class RecordGroupTests(unittest.TestCase):
    def test_repeated_marker_row_becomes_array(self):
        table = {
            "transactionCode": "TXN",
            "direction": "response",
            "headers": ["项目", "字段名称", "数据类型", "备注"],
            "rows": [
                {"项目": "输出", "字段名称": "错误码", "数据类型": "String(2)", "备注": ""},
                {
                    "项目": "以下数据项为多条记录",
                    "字段名称": "以下数据项为多条记录",
                    "数据类型": "以下数据项为多条记录",
                    "备注": "以下数据项为多条记录",
                },
                {"项目": "", "字段名称": "贷款唯一识别号", "数据类型": "String(50)", "备注": ""},
                {"项目": "", "字段名称": "贷款金额", "数据类型": "Number(10,2)", "备注": ""},
            ],
        }

        fields = _structured_rows(table, _evidence(), "TXN", {})

        self.assertEqual(["错误码", "recordList"], [field["name"] for field in fields])
        group = fields[1]
        self.assertEqual("ARRAY", group["type"]["targetType"])
        self.assertEqual(
            ["贷款唯一识别号", "贷款金额"],
            [field["name"] for field in group["subFields"]],
        )

    def test_marker_in_direction_column_becomes_array(self):
        table = {
            "transactionCode": "TXN",
            "direction": "response",
            "headers": ["项目", "字段名称", "数据类型", "备注"],
            "rows": [
                {
                    "项目": "输出",
                    "字段名称": "以下记录为多条记录",
                    "数据类型": "以下记录为多条记录",
                    "备注": "以下记录为多条记录",
                },
                {"项目": "输出", "字段名称": "贷款唯一识别号", "数据类型": "String(50)", "备注": ""},
                {"项目": "输出", "字段名称": "还款金额", "数据类型": "Number(10,2)", "备注": ""},
            ],
        }

        fields = _structured_rows(table, _evidence(), "TXN", {})

        self.assertEqual(["recordList"], [field["name"] for field in fields])
        self.assertEqual(
            ["贷款唯一识别号", "还款金额"],
            [field["name"] for field in fields[0]["subFields"]],
        )


if __name__ == "__main__":
    unittest.main()