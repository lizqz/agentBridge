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
from ir_pipeline.document import (
    DocumentEvidence,
    _field_table_evidence,
    _section_http_tokens,
    section_heading_interface_code,
)
from ir_pipeline.extractor import _backfill_http_endpoints


def _table_buffer(title: str, url: str | None = None) -> bytes:
    document = Document()
    document.add_paragraph("4. 接口数据项")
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


def _evidence(field_tables: list[dict]) -> DocumentEvidence:
    return DocumentEvidence(
        source_name="test.docx",
        source_path="test.docx",
        text="",
        paragraphs=[],
        fragments=[],
        tables=[],
        field_tables=field_tables,
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


class SectionHeadingCodeTests(unittest.TestCase):
    def test_interface_heading_derives_section_code_without_url(self) -> None:
        parsed = parse_docx(_table_buffer("4.1. 查询提取人商业贷款信息"))

        table = parsed.tables[0]
        self.assertEqual("SECTION_4_1", table.interface_code)
        self.assertTrue(table.title.startswith("4.1."))

    def test_non_interface_heading_is_not_promoted(self) -> None:
        self.assertIsNone(section_heading_interface_code("6.1. 网络接入方式"))
        self.assertIsNone(section_heading_interface_code("消息头格式"))

    def test_url_still_wins_over_section_heading(self) -> None:
        parsed = parse_docx(
            _table_buffer(
                "4.1. 查询提取人商业贷款信息",
                url="接口http://10.0.0.1:8080/xxx/query",
            )
        )

        table = parsed.tables[0]
        self.assertIsNone(table.interface_code)
        section_tokens = _section_http_tokens(
            ["4.1. 查询提取人商业贷款信息", "接口http://10.0.0.1:8080/xxx/query"]
        )
        evidence = _field_table_evidence(table, section_tokens)
        self.assertEqual({"QUERY"}, {row["transactionCode"] for row in evidence})
        self.assertEqual({"HTTP_ROUTE"}, {row["identifierSource"] for row in evidence})


class SemanticEndpointBackfillTests(unittest.TestCase):
    def test_missing_endpoint_is_derived_from_transaction_name(self) -> None:
        field_tables = [
            {
                "transactionCode": "SECTION_4_1",
                "identifierSource": "SECTION_HEADING",
                "title": "4.1. 查询提取人商业贷款信息",
                "direction": "request",
                "rows": [],
            }
        ]
        communications = [
            {
                "communicationId": "SECTION_4_1_COMMUNICATION",
                "transactionCodes": ["SECTION_4_1"],
                "entryType": "HTTP",
                "messageFormat": "XML",
                "characterEncoding": "UTF-8",
                "routingStrategy": "METHOD_LEVEL",
                "http": {"contentType": "application/xml"},
            }
        ]
        derived: list[dict[str, str]] = []

        result = _backfill_http_endpoints(
            communications, _evidence(field_tables), derived
        )

        self.assertEqual("/api/loan-query", result[0]["http"]["endpointPath"])
        self.assertEqual("POST", result[0]["http"]["method"])
        self.assertEqual(
            [{"transactionCode": "SECTION_4_1", "endpointPath": "/api/loan-query"}],
            derived,
        )

    def test_document_endpoint_is_kept_when_present(self) -> None:
        communications = [
            {
                "transactionCodes": ["QUERY"],
                "entryType": "HTTP",
                "http": {"endpointPath": "/gjj/query", "method": "POST"},
            }
        ]
        derived: list[dict[str, str]] = []

        result = _backfill_http_endpoints(communications, _evidence([]), derived)

        self.assertEqual("/gjj/query", result[0]["http"]["endpointPath"])
        self.assertEqual([], derived)


if __name__ == "__main__":
    unittest.main()
