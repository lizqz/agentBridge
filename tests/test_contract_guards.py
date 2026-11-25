from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_pipeline.document import DocumentEvidence  # noqa: E402
from ir_engine.common import referenced_code_tables  # noqa: E402
from ir_engine.generator import _field_java_type  # noqa: E402
from ir_pipeline.decision import _java_name  # noqa: E402
from ir_pipeline.extractor import (  # noqa: E402
    _backfill_http_endpoints,
    _declaration_code_tables,
    _document_http_endpoints,
    _drop_crypto_explanation_transactions,
    _mark_encrypted_payloads,
    _parse_enum_values,
    _structured_cryptography,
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

    def test_inline_declarations_become_global_code_tables(self) -> None:
        tables = _declaration_code_tables(
            evidence(
                [
                    "业务流水号（业务类型(50：城市更新项目信息查询)+金融许可证号）",
                    "业务流水号（业务类型(51：项目专项贷款信息报送)+金融许可证号）",
                ]
            )
        )

        self.assertEqual(1, len(tables))
        self.assertEqual("BUSINESS_TYPE", tables[0]["dimensionName"])
        self.assertEqual(
            ["50", "51"], [item["code"] for item in tables[0]["values"]]
        )

    def test_unknown_inline_dimension_uses_generic_code_set(self) -> None:
        tables = _declaration_code_tables(
            evidence(["材料类型（A：证明）", "材料类型（B：说明）"])
        )

        self.assertEqual(1, len(tables))
        self.assertEqual("CODE_SET_1", tables[0]["dimensionName"])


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


class CryptographyEvidenceTests(unittest.TestCase):
    def test_sm4_only_document_uses_static_ecb_scheme(self) -> None:
        doc = evidence(
            [
                "报文采用 SM4（ECB）加密，密文示例："
                "A3C3F1B2C3D4E5F60718293A4B5C6D7E"
            ]
        )

        policy = _structured_cryptography(doc, ["query"])["policies"][0]

        self.assertEqual("STATIC_SM4_ECB", policy["schemeId"])
        self.assertEqual("HEX", policy["ciphertextEncoding"])
        self.assertEqual(
            "STATIC_SYMMETRIC_KEY", policy["keyReferences"][0]["purpose"]
        )

    def test_sm2_and_sm4_document_uses_envelope_scheme(self) -> None:
        doc = evidence(["采用 SM2 与 SM4 数字信封，每次请求生成会话密钥"])

        policy = _structured_cryptography(doc, ["TX_A"])["policies"][0]

        self.assertEqual("ENVELOPE_SM2_SM4", policy["schemeId"])
        self.assertEqual("PEER_PUBLIC_KEY", policy["keyReferences"][0]["purpose"])


class EncryptedPayloadTests(unittest.TestCase):
    def test_payload_field_becomes_string_and_keeps_subfields(self) -> None:
        field = {
            "name": "data",
            "description": "业务数据",
            "note": "加密方式见第 4 部分",
            "required": True,
            "type": {"documentType": "object", "targetType": "OBJECT"},
            "subFields": [
                {
                    "name": "x",
                    "description": "x",
                    "required": True,
                    "type": {"documentType": "string", "targetType": "STRING"},
                }
            ],
        }
        tables = [
            {
                "transactionCode": "query",
                "requestFields": [field],
                "responseFields": [],
            }
        ]
        cryptography = {
            "policies": [{"transactionCode": "query", "schemeId": "STATIC_SM4_ECB"}]
        }

        _mark_encrypted_payloads(tables, cryptography)

        self.assertTrue(field["encryptedPayload"])
        self.assertEqual("String", _field_java_type(field)[0])
        self.assertEqual(1, len(field["subFields"]))


class NamingTests(unittest.TestCase):
    def test_transaction_code_is_split_into_words(self) -> None:
        self.assertEqual("GetToken", _java_name("getToken"))
        self.assertEqual("TxA", _java_name("TX_A"))
        self.assertEqual("Query", _java_name("query"))


class GlobalCodeTableTests(unittest.TestCase):
    def test_global_tables_are_kept_without_field_reference(self) -> None:
        ir = {
            "fieldTables": [],
            "codeTables": [
                {"dimensionName": "BUSINESS_TYPE", "scope": "GLOBAL"},
                {"dimensionName": "UNUSED", "scope": "TRANSACTION"},
            ],
        }

        self.assertEqual(
            ["BUSINESS_TYPE"],
            [item["dimensionName"] for item in referenced_code_tables(ir)],
        )


if __name__ == "__main__":
    unittest.main()