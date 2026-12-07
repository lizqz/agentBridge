"""报文示例 XML 名保留与无 URL 场景语义化 HTTP 路径的回归测试。"""

from __future__ import annotations

import unittest

from ir_pipeline.confirmation import (
    _automatic_field,
    prepare_ir_for_automatic_confirmation,
)
from ir_pipeline.http_paths import semantic_endpoint_path
from ir_pipeline.validation import validate_predecision_ir
from webapp.confirmation_forms import apply_communication_form


def _partial_ir() -> dict:
    return {
        "document": {"fileName": "示例.docx"},
        "transactions": [
            {
                "transactionCode": "QUERY",
                "transactionName": "查询提取人商业贷款信息",
                "entryType": "HTTP",
            },
            {
                "transactionCode": "SINGLE",
                "transactionName": "单笔按时间段获取还贷数据",
                "entryType": "HTTP",
            },
        ],
        "fieldTables": [
            {
                "transactionCode": "QUERY",
                "requestPayloadName": "ROOT",
                "responsePayloadName": "ROOT",
                "requestFields": [
                    {
                        "name": "身份证",
                        "documentName": "SBZ1",
                        "description": "身份证号",
                        "type": {"documentType": "string", "targetType": "STRING"},
                        "required": True,
                    }
                ],
                "responseFields": [
                    {
                        "name": "记录明细",
                        "documentName": "DETAILS",
                        "description": "多条记录",
                        "type": {
                            "documentType": "array",
                            "targetType": "ARRAY",
                            "itemType": "OBJECT",
                        },
                        "required": False,
                        "subFields": [
                            {
                                "name": "贷款唯一识别号",
                                "documentName": "BZ1",
                                "description": "贷款唯一识别号",
                                "type": {
                                    "documentType": "string",
                                    "targetType": "STRING",
                                },
                                "required": True,
                            }
                        ],
                    }
                ],
            }
        ],
        "codeTables": [],
        "cryptography": {
            "globalSwitchReference": {
                "referenceType": "CONFIG_ITEM",
                "referenceName": "crypto.enabled",
            },
            "policies": [
                {
                    "transactionCode": "QUERY",
                    "schemeId": "NONE",
                    "enabledReference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": "crypto.enabled",
                    },
                    "algorithms": {
                        "keyTransport": "NONE",
                        "payloadCipher": "NONE",
                        "mode": "NONE",
                        "signature": "NONE",
                    },
                    "ciphertextEncoding": "NONE",
                    "keyReferences": [],
                    "sessionKey": {"perMessage": False, "lengthBytes": 0},
                }
            ],
        },
        "communications": [],
    }


class AutomaticFieldXmlNameTests(unittest.TestCase):
    def test_automatic_field_keeps_document_name(self) -> None:
        field = _automatic_field(
            {
                "name": "身份证",
                "documentName": "SBZ1",
                "description": "身份证号",
                "type": {"documentType": "string", "targetType": "STRING"},
                "required": True,
            },
            label="字段",
            dimensions=set(),
            actions=[],
        )
        self.assertEqual(field["documentName"], "SBZ1")

    def test_automatic_confirmation_keeps_payload_names_and_document_names(
        self,
    ) -> None:
        prepared, _actions = prepare_ir_for_automatic_confirmation(_partial_ir())
        table = prepared["fieldTables"][0]
        self.assertEqual(table["requestPayloadName"], "ROOT")
        self.assertEqual(table["responsePayloadName"], "ROOT")
        self.assertEqual(table["requestFields"][0]["documentName"], "SBZ1")
        self.assertEqual(table["responseFields"][0]["documentName"], "DETAILS")
        self.assertEqual(
            table["responseFields"][0]["subFields"][0]["documentName"], "BZ1"
        )
        validate_predecision_ir(prepared)


class SemanticEndpointTests(unittest.TestCase):
    def test_semantic_path_follows_interface_purpose(self) -> None:
        self.assertEqual(
            semantic_endpoint_path("查询提取人商业贷款信息", "QUERY"),
            "/api/loan-query",
        )
        self.assertEqual(
            semantic_endpoint_path("单笔按时间段获取还贷数据", "SINGLE"),
            "/api/loan-detail-query",
        )

    def test_semantic_path_falls_back_to_transaction_code(self) -> None:
        self.assertEqual(semantic_endpoint_path("", "TX_AUTO"), "/api/tx-auto")

    def test_http_form_without_document_url_uses_semantic_path(self) -> None:
        updated = apply_communication_form(
            _partial_ir(),
            ["QUERY", "SINGLE"],
            "HTTP",
            "XML",
            "UTF-8",
            "METHOD_LEVEL",
            endpoint_template="",
            content_type="application/xml",
        )
        paths = {
            item["transactionCodes"][0]: item["http"]["endpointPath"]
            for item in updated["communications"]
            if item.get("http")
        }
        self.assertEqual(paths["QUERY"], "/api/loan-query")
        self.assertEqual(paths["SINGLE"], "/api/loan-detail-query")
        self.assertEqual(len(set(paths.values())), 2)


if __name__ == "__main__":
    unittest.main()
