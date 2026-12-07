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


class SampleLayoutTests(unittest.TestCase):
    def test_table_cell_xml_sample_is_recognized(self) -> None:
        from core.docparse import _table_xml_sample_text

        raw = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<ROOT><SUMMARY><ZXBH>330801</ZXBH></SUMMARY></ROOT>"
        )
        self.assertEqual(_table_xml_sample_text([[raw]]), raw)
        self.assertIsNone(_table_xml_sample_text([["<ROOT>", "<SUMMARY>"]]))
        self.assertIsNone(_table_xml_sample_text([["普通表格内容"]]))

    def test_sample_layout_overrides_field_set_order_and_root(self) -> None:
        evidence = DocumentEvidence(
            source_name="doc.docx",
            source_path="doc.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[
                {
                    "tableIndex": 1,
                    "title": "QUERY 应答内容",
                    "transactionCode": "QUERY",
                    "direction": "response",
                    "contextHeading": "4.1. 查询",
                    "headers": ["项目", "字段名称", "数据类型", "备注"],
                    "rows": [
                        {
                            "项目": "输出",
                            "字段名称": "商贷记录数",
                            "数据类型": "String(2)",
                            "备注": "",
                        },
                        {
                            "项目": "以下数据项为多条记录",
                            "字段名称": "以下数据项为多条记录",
                            "数据类型": "以下数据项为多条记录",
                            "备注": "以下数据项为多条记录",
                        },
                        {
                            "项目": "",
                            "字段名称": "贷款唯一识别号",
                            "数据类型": "String(50)",
                            "备注": "",
                        },
                        {
                            "项目": "",
                            "字段名称": "贷款状态",
                            "数据类型": "String(1)",
                            "备注": "",
                        },
                    ],
                }
            ],
            code_tables=[],
            samples=[],
            redaction_count=0,
            xml_samples=[
                {
                    "interfaceCode": "QUERY",
                    "direction": "response",
                    "root": "ROOT",
                    "elements": ["SUMMARY", "MSZBS", "DETAILS", "DETAIL", "BZ1"],
                    "rawText": (
                        "<ROOT>"
                        "<SUMMARY><MSZBS>商贷记录数</MSZBS></SUMMARY>"
                        "<DETAILS><DETAIL><BZ1>贷款唯一识别号</BZ1></DETAIL></DETAILS>"
                        "</ROOT>"
                    ),
                }
            ],
        )

        table = _structured_field_tables(evidence, ["QUERY"], {})[0]

        self.assertEqual("ROOT", table["responsePayloadName"])
        self.assertEqual(
            ["SUMMARY", "DETAILS"],
            [field["documentName"] for field in table["responseFields"]],
        )
        summary, details = table["responseFields"]
        self.assertEqual(
            ["MSZBS"], [field["documentName"] for field in summary["subFields"]]
        )
        detail = details["subFields"][0]
        self.assertEqual("DETAIL", detail["documentName"])
        self.assertEqual("ARRAY", detail["type"]["targetType"])
        detail_names = [field["documentName"] for field in detail["subFields"]]
        self.assertEqual(["BZ1", "贷款状态"], detail_names)
        self.assertIn("报文示例未包含", detail["subFields"][1]["note"])

    def test_sample_leaf_without_table_field_is_added(self) -> None:
        evidence = DocumentEvidence(
            source_name="doc.docx",
            source_path="doc.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[
                {
                    "tableIndex": 1,
                    "title": "QUERY 请求内容",
                    "transactionCode": "QUERY",
                    "direction": "request",
                    "contextHeading": "4.1. 查询",
                    "headers": ["字段名称", "数据类型"],
                    "rows": [
                        {
                            "字段名称": "身份证",
                            "数据类型": "String(18)",
                        }
                    ],
                }
            ],
            code_tables=[],
            samples=[],
            redaction_count=0,
            xml_samples=[
                {
                    "interfaceCode": "QUERY",
                    "direction": "request",
                    "root": "ROOT",
                    "elements": ["SUMMARY", "ZXBH", "SBZ1"],
                    "rawText": (
                        "<ROOT><SUMMARY><ZXBH>330801</ZXBH>"
                        "<SBZ1>身份证号</SBZ1></SUMMARY></ROOT>"
                    ),
                }
            ],
        )

        table = _structured_field_tables(evidence, ["QUERY"], {})[0]
        summary = table["requestFields"][0]
        self.assertEqual("SUMMARY", summary["documentName"])
        self.assertEqual(
            ["ZXBH", "SBZ1"], [field["documentName"] for field in summary["subFields"]]
        )
        self.assertEqual("身份证", summary["subFields"][1]["name"])
        self.assertEqual("zxbh", summary["subFields"][0]["name"])

    def _residual_evidence(self) -> DocumentEvidence:
        return DocumentEvidence(
            source_name="doc.docx",
            source_path="doc.docx",
            text="",
            paragraphs=[],
            fragments=[],
            tables=[],
            field_tables=[
                {
                    "tableIndex": 1,
                    "title": "QUERY 应答内容",
                    "transactionCode": "QUERY",
                    "direction": "response",
                    "contextHeading": "4.1. 查询",
                    "headers": ["字段名称", "数据类型"],
                    "rows": [{"字段名称": "贷款标识", "数据类型": "String(50)"}],
                }
            ],
            code_tables=[],
            samples=[],
            redaction_count=0,
            xml_samples=[
                {
                    "interfaceCode": "QUERY",
                    "direction": "response",
                    "root": "ROOT",
                    "elements": ["BZ1"],
                    "rawText": "<ROOT><BZ1>唯一编号</BZ1></ROOT>",
                }
            ],
        )

    def test_llm_matches_residual_field_with_evidence(self) -> None:
        calls: list[list[dict[str, str]]] = []

        def fake_llm(messages):
            calls.append(messages)
            return {
                "matches": [
                    {"tag": "BZ1", "field": "贷款标识", "evidence": "唯一编号"}
                ]
            }

        table = _structured_field_tables(
            self._residual_evidence(), ["QUERY"], {}, fake_llm
        )[0]

        self.assertEqual(1, len(calls))
        field = table["responseFields"][0]
        self.assertEqual("BZ1", field["documentName"])
        self.assertEqual("贷款标识", field["name"])
        self.assertIn("模型匹配依据：唯一编号", field["note"])

    def test_llm_match_without_evidence_is_rejected(self) -> None:
        def fake_llm(messages):
            return {
                "matches": [
                    {"tag": "BZ1", "field": "贷款标识", "evidence": "原文没有这句话"}
                ]
            }

        table = _structured_field_tables(
            self._residual_evidence(), ["QUERY"], {}, fake_llm
        )[0]

        field = table["responseFields"][0]
        self.assertEqual("BZ1", field["documentName"])
        self.assertNotEqual("贷款标识", field["name"])
        self.assertIn("待确认", field["note"])



if __name__ == "__main__":
    unittest.main()
