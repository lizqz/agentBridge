from __future__ import annotations

import unittest

from ir_pipeline.document import DocumentEvidence
from ir_pipeline.extractor import (
    _apply_sample_casing,
    _discovered_transaction_codes,
    _structured_field_tables,
    _structured_sample_fields,
)


def _evidence(
    paragraphs: list[str], field_tables: list[dict] | None = None
) -> DocumentEvidence:
    return DocumentEvidence(
        source_name="doc.docx",
        source_path="doc.docx",
        text="\n".join(paragraphs),
        paragraphs=list(paragraphs),
        fragments=[],
        tables=[],
        field_tables=list(field_tables or []),
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


class TransactionHeadingDiscoveryTests(unittest.TestCase):
    def test_name_code_headings_are_discovered(self) -> None:
        evidence = _evidence(
            [
                "4.2.1. 接口探测(SYS600)",
                "接口探测(SYS600)",
                "系统签退(BDC002)",
                "统一社会信用代码查询(BDC305)",
                "企业统一社会信用代码变动通知(SBDC101)",
            ]
        )

        codes = _discovered_transaction_codes(evidence)

        for expected in ("SYS600", "BDC002", "BDC305", "SBDC101"):
            self.assertIn(expected, codes)

    def test_revision_rows_do_not_create_transactions(self) -> None:
        evidence = _evidence(
            ["2.0 | 2018/03/05 | 新增备用字段（示例(ABC999)），不涉及交易"]
        )

        self.assertNotIn("ABC999", _discovered_transaction_codes(evidence))


class SampleFieldMappingTests(unittest.TestCase):
    def test_xml_response_sample_fields_are_mapped_to_transaction(self) -> None:
        evidence = _evidence(
            [
                "系统签到(BDC001)",
                "输出格式",
                "样例",
                "<message>",
                "<head>",
                "</head>",
                "<body>",
                '<field name="HandKey">abc</field>',
                "</body>",
                "</message>",
            ]
        )

        fields = _structured_sample_fields(evidence)

        self.assertEqual(["HandKey"], fields["BDC001"]["response"])
        self.assertEqual([], fields["BDC001"]["request"])

    def test_return_field_is_moved_out_of_request_by_sample(self) -> None:
        field_tables = [
            {
                "transactionCode": "BDC001",
                "direction": "request",
                "title": "BDC001 请求内容",
                "headers": ["节点", "字段名称", "中文描述", "数据类型", "是否必须", "备注"],
                "rows": [
                    {
                        "节点": "BODY",
                        "字段名称": "HandKey",
                        "中文描述": "会话密钥密文",
                        "数据类型": "Char(512)",
                        "是否必须": "M",
                        "备注": "数据应该系统生产的会话密钥密码",
                    }
                ],
            }
        ]
        evidence = _evidence(
            [
                "系统签到(BDC001)",
                "输出格式",
                "<message>",
                "<body>",
                '<field name="HandKey">abc</field>',
                "</body>",
                "</message>",
            ],
            field_tables,
        )

        tables = {
            item["transactionCode"]: item
            for item in _structured_field_tables(evidence, ["BDC001"], {})
        }

        table = tables["BDC001"]
        self.assertFalse(
            any(field["name"] == "HandKey" for field in table["requestFields"])
        )
        self.assertTrue(
            any(field["name"] == "HandKey" for field in table["responseFields"])
        )


class SampleCasingTests(unittest.TestCase):
    def test_sample_spelling_overrides_field_table_case(self) -> None:
        evidence = DocumentEvidence(
            source_name="doc.docx",
            source_path="doc.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[],
            code_tables=[],
            samples=[],
            redaction_count=0,
            xml_samples=[
                {
                    "interfaceCode": "2132",
                    "contextHeading": "6.1.1.3 数据样例",
                    "root": "AccountOpenApplyInfo",
                    "elements": ["ReqCode", "AdmiArea"],
                }
            ],
        )
        field_table = {
            "transactionCode": "2132",
            "requestPayloadName": "accountopenapplyinfo",
            "responseFields": [],
            "requestFields": [
                {"name": "reqcode", "documentName": "reqcode"},
                {"name": "admiArea"},
                {"name": "status"},
            ],
        }

        _apply_sample_casing(evidence, field_table)

        self.assertEqual("AccountOpenApplyInfo", field_table["requestPayloadName"])
        self.assertEqual("ReqCode", field_table["requestFields"][0]["documentName"])
        self.assertEqual("AdmiArea", field_table["requestFields"][1]["documentName"])
        self.assertNotIn("documentName", field_table["requestFields"][2])


if __name__ == "__main__":
    unittest.main()