from __future__ import annotations

import sys
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import FIELD_TABLE, parse_docx
from ir_pipeline.table_headers import (
    build_table_header_mapper,
    normalize_table_headers,
)


class TableHeaderMappingTests(unittest.TestCase):
    def test_llm_maps_unknown_headers(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            return {
                "columns": [
                    {"index": 0, "role": "direction"},
                    {"index": 1, "role": "name"},
                    {"index": 2, "role": "type"},
                ]
            }

        mapped = normalize_table_headers(
            ["列A", "列B", "列C"],
            [["输入", "身份证", "string(18)"], ["输出", "错误码", "String(2)"]],
            llm_callable=fake_llm,
        )

        self.assertEqual(["项目", "字段名称", "数据类型"], mapped)
        self.assertEqual(1, len(calls))

    def test_invalid_mapping_retries_then_falls_back(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            return {"columns": [{"index": 0, "role": "name"}]}

        result = normalize_table_headers(
            ["A", "B"],
            [["x", "y"], ["u", "v"]],
            llm_callable=fake_llm,
            max_attempts=2,
        )

        self.assertIsNone(result)
        self.assertEqual(2, len(calls))

    def test_llm_exception_falls_back(self):
        def broken_llm(messages):
            raise RuntimeError("provider down")

        result = normalize_table_headers(
            ["A", "B", "C"],
            [["x", "y", "z"], ["1", "2", "3"]],
            llm_callable=broken_llm,
            max_attempts=1,
        )

        self.assertIsNone(result)

    def test_cache_avoids_repeated_calls(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            return {
                "columns": [
                    {"index": 0, "role": "name"},
                    {"index": 1, "role": "type"},
                ]
            }

        mapper = build_table_header_mapper(fake_llm)
        headers = ["A", "B"]
        rows = [["x", "String"], ["y", "Number"]]

        first = mapper(headers, rows)
        second = mapper(headers, rows)

        self.assertEqual(first, second)
        self.assertEqual(1, len(calls))

    def test_revision_table_is_skipped_without_llm(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            return {"columns": []}

        result = normalize_table_headers(
            ["修订日期", "版本号", "审核人"],
            [["2013-11-13", "1.0", "张三"], ["2014-01-01", "1.1", "李四"]],
            llm_callable=fake_llm,
        )

        self.assertIsNone(result)
        self.assertEqual([], calls)

    def test_standard_headers_use_rules_without_llm(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            return {"table": "other", "columns": []}

        mapped = normalize_table_headers(
            ["字段名称", "数据类型", "长度", "必填", "备注"],
            [
                ["ReqCode", "string", "50", "是", "申请单编码"],
                ["Mode", "int", "2", "否", "交换方式"],
            ],
            llm_callable=fake_llm,
        )

        self.assertEqual(
            ["字段名称", "数据类型", "长度", "是否必须", "备注"], mapped
        )
        self.assertEqual([], calls)

    def test_non_field_table_is_skipped_without_retry(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            return {"table": "other", "columns": []}

        result = normalize_table_headers(
            ["列一", "列二"],
            [["a", "b"], ["c", "d"]],
            llm_callable=fake_llm,
            max_attempts=2,
        )

        self.assertIsNone(result)
        self.assertEqual(1, len(calls))

    def test_retry_prompt_offers_other_table_exit(self):
        calls = []

        def fake_llm(messages):
            calls.append(messages)
            if len(calls) == 1:
                return {"columns": []}
            return {"table": "other", "columns": []}

        result = normalize_table_headers(
            ["X", "Y"],
            [["1", "2"], ["3", "4"]],
            llm_callable=fake_llm,
            max_attempts=2,
        )

        self.assertIsNone(result)
        self.assertEqual(2, len(calls))
        self.assertIn('"table":"other"', calls[1][-1]["content"])


class ParseDocxHeaderMapperTests(unittest.TestCase):
    def test_parse_docx_uses_injected_mapper(self):
        document = Document()
        table = document.add_table(rows=3, cols=3)
        for cell, value in zip(table.rows[0].cells, ("A", "B", "C")):
            cell.text = value
        for row, values in zip(
            table.rows[1:], (("x1", "x2", "x3"), ("y1", "y2", "y3"))
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        received = []

        def mapper(headers, rows, context=None):
            received.append(
                (list(headers), [list(row) for row in rows], dict(context or {}))
            )
            return ["字段名称", "数据类型", "备注"]

        parsed = parse_docx(buffer.getvalue(), header_mapper=mapper)

        self.assertEqual(1, len(received))
        self.assertEqual(1, len(parsed.field_tables))
        self.assertEqual(FIELD_TABLE, parsed.field_tables[0].kind)
        self.assertEqual("表格 0", received[0][2].get("title"))
        self.assertEqual(
            ["字段名称", "数据类型", "备注"], parsed.field_tables[0].headers
        )


if __name__ == "__main__":
    unittest.main()