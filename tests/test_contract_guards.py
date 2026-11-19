from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_pipeline.document import DocumentEvidence  # noqa: E402
from ir_pipeline.extractor import (  # noqa: E402
    _backfill_http_endpoints,
    _business_type_code_table,
    _document_http_endpoints,
    _drop_crypto_explanation_transactions,
    _parse_enum_values,
)
from webapp.confirmation_forms import (  # noqa: E402
    _endpoint,
    _existing_http_paths,
    apply_communication_form,
)


def evidence(paragraphs: list[str]) -> DocumentEvidence:
    return DocumentEvidence(
        source_name="doc.docx",
        source_path="doc.docx",
        text="\n".join(paragraphs),
        paragraphs=list(paragraphs),
        fragments=[],
        tables=[],
        field_tables=[],
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


class EnumExtractionTests(unittest.TestCase):
    def test_space_separated_enum_values_are_extracted(self) -> None:
        values = _parse_enum_values(
            "1 按项目名称查询；2 按实施主体查询；"
            "3 按所在行政区和起始、终止时间查询（跨度不能超过一年）"
        )

        self.assertEqual(["1", "2", "3"], [item["code"] for item in values])
        self.assertEqual("按项目名称查询", values[0]["meaning"])

    def test_measure_words_are_not_treated_as_enum_values(self) -> None:
        self.assertEqual([], _parse_enum_values("格式：yyyy-MM-dd；18 位（不够 18 位的左补零）"))

    def test_business_type_declarations_become_a_code_table(self) -> None:
        table = _business_type_code_table(
            evidence(
                [
                    "业务流水号（业务类型(50：城市更新项目信息查询)+金融许可证号）",
                    "业务流水号（业务类型(51：项目专项贷款信息报送)+金融许可证号）",
                ]
            )
        )

        self.assertIsNotNone(table)
        self.assertEqual("BUSINESS_TYPE", table["codeSetId"])
        self.assertEqual(["50", "51"], [item["code"] for item in table["values"]])


class TransactionGuardTests(unittest.TestCase):
    def test_crypto_algorithm_section_is_not_a_transaction(self) -> None:
        doc = evidence(["接口采用 SM4（ECB）对称加解密算法对请求及响应内容进行加解密处理。"])
        transactions = [
            {"transactionCode": "getToken", "transactionName": "token 生成接口"},
            {"transactionCode": "ECB", "transactionName": doc.text},
        ]

        kept = _drop_crypto_explanation_transactions(transactions, doc)

        self.assertEqual(["getToken"], [item["transactionCode"] for item in kept])

    def test_crypto_code_with_field_evidence_is_kept(self) -> None:
        doc = evidence(["SM4 字段查询接口"])
        doc = DocumentEvidence(
            source_name=doc.source_name,
            source_path=doc.source_path,
            text=doc.text,
            paragraphs=doc.paragraphs,
            fragments=[],
            tables=[],
            field_tables=[{"transactionCode": "SM4"}],
            code_tables=[],
            samples=[],
            redaction_count=0,
        )
        transactions = [
            {"transactionCode": "SM4", "transactionName": "SM4 加解密算法说明"},
        ]

        self.assertEqual(
            1, len(_drop_crypto_explanation_transactions(transactions, doc))
        )


class DocumentEndpointTests(unittest.TestCase):
    def test_endpoints_are_read_from_document_url_lines(self) -> None:
        doc = evidence(
            [
                "地址：http://ip:port/cbirc/auth/getToken",
                "地址：http://ip:port/cbirc/zjw/csgxxm/query",
            ]
        )

        self.assertEqual(
            ["/cbirc/auth/getToken", "/cbirc/zjw/csgxxm/query"],
            _document_http_endpoints(doc),
        )

    def test_missing_endpoint_is_backfilled_by_transaction_code(self) -> None:
        doc = evidence(
            [
                "地址：http://ip:port/cbirc/auth/getToken",
                "地址：http://ip:port/cbirc/zjw/csgxxm/query",
            ]
        )
        communications = [
            {"transactionCodes": ["getToken"], "entryType": "HTTP", "http": {}},
            {"transactionCodes": ["query"], "entryType": "HTTP"},
        ]

        backfilled = _backfill_http_endpoints(communications, doc)

        self.assertEqual(
            "/cbirc/auth/getToken", backfilled[0]["http"]["endpointPath"]
        )
        self.assertEqual(
            "/cbirc/zjw/csgxxm/query", backfilled[1]["http"]["endpointPath"]
        )

    def test_existing_endpoint_is_not_overwritten(self) -> None:
        doc = evidence(["地址：http://ip:port/cbirc/auth/getToken"])
        communications = [
            {
                "transactionCodes": ["getToken"],
                "entryType": "HTTP",
                "http": {"endpointPath": "/custom/token"},
            }
        ]

        backfilled = _backfill_http_endpoints(communications, doc)

        self.assertEqual("/custom/token", backfilled[0]["http"]["endpointPath"])


class CommunicationFormEndpointTests(unittest.TestCase):
    def test_document_path_is_kept_when_default_template_is_submitted(self) -> None:
        partial_ir = {
            "transactions": [{"transactionCode": "getToken"}],
            "communications": [
                {
                    "transactionCodes": ["getToken"],
                    "entryType": "HTTP",
                    "messageFormat": "JSON",
                    "characterEncoding": "UTF-8",
                    "routingStrategy": "METHOD_LEVEL",
                    "http": {
                        "method": "POST",
                        "endpointPath": "/cbirc/auth/getToken",
                        "contentType": "application/json",
                    },
                }
            ],
        }

        self.assertEqual(
            {"getToken": "/cbirc/auth/getToken"}, _existing_http_paths(partial_ir)
        )
        updated = apply_communication_form(
            partial_ir,
            ["getToken"],
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            endpoint_template="/gjj/{transactionCode}",
            content_type="application/json",
        )
        self.assertEqual(
            "/cbirc/auth/getToken", updated["communications"][0]["http"]["endpointPath"]
        )

    def test_explicit_template_still_wins_over_existing_path(self) -> None:
        self.assertEqual(
            "/custom/gettoken",
            _endpoint(
                "/custom/{transactionCode}",
                "getToken",
                1,
                "METHOD_LEVEL",
                "/cbirc/auth/getToken",
            ),
        )


if __name__ == "__main__":
    unittest.main()