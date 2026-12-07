from __future__ import annotations

import sys
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import parse_docx
from ir_engine.common import DEFAULT_SCHEMA
from ir_pipeline.document import (
    DocumentEvidence,
    _field_table_evidence,
    _section_http_tokens,
    _section_transaction_code,
    document_http_tokens,
)
from ir_pipeline.extractor import (
    _section_transaction_candidates,
    _structured_transactions,
)
from ir_pipeline.validation import validate_group


def _evidence(field_tables, text="", paragraphs=None):
    return DocumentEvidence(
        source_name="test.docx",
        source_path="test.docx",
        text=text,
        paragraphs=paragraphs or [],
        fragments=[],
        tables=[],
        field_tables=field_tables,
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


def _table_buffer(title="4.1. 查询提取人商业贷款信息", url=None):
    document = Document()
    document.add_heading(title, level=2)
    if url:
        document.add_paragraph(url)
    table = document.add_table(rows=3, cols=4)
    for cell, value in zip(
        table.rows[0].cells, ("项目", "数据内容", "数据类型", "说明")
    ):
        cell.text = value
    for row, values in zip(
        table.rows[1:],
        (
            ("输入", "身份证", "string(18)", ""),
            ("输出", "错误码", "String(2)", "00，表示有记录"),
        ),
    ):
        for cell, value in zip(row.cells, values):
            cell.text = value
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


class SectionTransactionCodeTests(unittest.TestCase):
    def test_section_code_from_title(self):
        self.assertEqual(
            "SECTION_4_1", _section_transaction_code("4.1. 查询提取人商业贷款信息")
        )
        self.assertIsNone(_section_transaction_code("表格 3"))

    def test_candidates_deduplicate_by_section(self):
        evidence = _evidence(
            [
                {
                    "transactionCode": "SECTION_4_1",
                    "title": "4.1. 查询提取人商业贷款信息 请求内容",
                    "direction": "request",
                },
                {
                    "transactionCode": "SECTION_4_1",
                    "title": "4.1. 查询提取人商业贷款信息 应答内容",
                    "direction": "response",
                },
            ],
            text="接口 http://host/query",
        )

        self.assertEqual(
            [
                {
                    "transactionCode": "SECTION_4_1",
                    "transactionName": "查询提取人商业贷款信息",
                    "identifierSource": "SECTION_HEADING",
                    "entryType": "HTTP",
                }
            ],
            _section_transaction_candidates(evidence),
        )

    def test_section_http_tokens_map_url_path(self):
        paragraphs = [
            "4.1. 查询提取人商业贷款信息",
            "接口http://host:8080/xxx/query",
            "4.2. 按月商贷银行还款数据",
            "接口http://host:8080/xxx/repayment",
        ]

        self.assertEqual(
            {"4.1": "query", "4.2": "repayment"}, _section_http_tokens(paragraphs)
        )
        self.assertEqual(["query", "repayment"], document_http_tokens(paragraphs))

    def test_docx_tables_link_to_url_token(self):
        parsed = parse_docx(
            _table_buffer("4.1. 查询提取人商业贷款信息", "接口http://10.0.0.1/xxx/query")
        )
        section_tokens = _section_http_tokens(
            ["4.1. 查询提取人商业贷款信息", "接口http://10.0.0.1/xxx/query"]
        )
        evidence_rows = _field_table_evidence(parsed.field_tables[0], section_tokens)

        self.assertEqual({"QUERY"}, {row["transactionCode"] for row in evidence_rows})
        self.assertEqual(
            {"HTTP_ROUTE"}, {row["identifierSource"] for row in evidence_rows}
        )

    def test_docx_tables_fall_back_to_section_code(self):
        parsed = parse_docx(_table_buffer("4.1. 查询提取人商业贷款信息"))
        evidence_rows = _field_table_evidence(parsed.field_tables[0], {})

        self.assertEqual(
            {"SECTION_4_1"}, {row["transactionCode"] for row in evidence_rows}
        )
        self.assertEqual(
            {"SECTION_HEADING"}, {row["identifierSource"] for row in evidence_rows}
        )

    def test_structured_transactions_carry_identifier_source(self):
        evidence = _evidence(
            [
                {
                    "transactionCode": "QUERY",
                    "identifierSource": "HTTP_ROUTE",
                    "title": "4.1. 查询提取人商业贷款信息 请求内容",
                    "direction": "request",
                },
                {
                    "transactionCode": "SECTION_4_4",
                    "identifierSource": "SECTION_HEADING",
                    "title": "4.4. 单笔按时间段获取还贷数据 请求内容",
                    "direction": "request",
                },
            ],
            text="接口 http://host/query",
        )

        transactions = _structured_transactions(evidence)

        self.assertEqual(
            {"QUERY": "HTTP_ROUTE", "SECTION_4_4": "SECTION_HEADING"},
            {
                item["transactionCode"]: item["identifierSource"]
                for item in transactions
            },
        )
        self.assertEqual([], validate_group("transactions", transactions, DEFAULT_SCHEMA))


if __name__ == "__main__":
    unittest.main()