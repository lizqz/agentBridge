from __future__ import annotations

import sys
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
DOCPARSE_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "docparse"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (  # noqa: E402
    CODE_TABLE,
    FIELD_TABLE,
    IRRELEVANT_TABLE,
    classify_table,
    parse_docx,
)


class DocxParsingTests(unittest.TestCase):
    DOCUMENT = ROOT / "公积金冲还商业贷款接口文档(4).docx"

    @classmethod
    def setUpClass(cls):
        cls.parsed = parse_docx(cls.DOCUMENT)

    def test_real_document_recognizes_only_supported_tables(self):
        self.assertEqual(15, self.parsed.table_count)
        self.assertEqual(8, len(self.parsed.field_tables))
        self.assertEqual(4, len(self.parsed.code_tables))
        self.assertEqual([0, 1, 14], self.parsed.skipped_table_indices)
        self.assertEqual(
            list(range(2, 14)), [table.index for table in self.parsed.tables]
        )

    def test_yiwu_document_recognizes_fields_and_transactions(self):
        parsed = parse_docx(
            DOCPARSE_FIXTURES / "yiwu-quick-loan-bank-interface-2026.docx"
        )

        self.assertGreater(len(parsed.field_tables), 0)
        self.assertGreater(len(parsed.transaction_codes), 0)

    def test_bank_direct_document_recognizes_fields_and_transactions(self):
        parsed = parse_docx(
            DOCPARSE_FIXTURES / "bank-direct-interface-20250624.docx"
        )

        self.assertGreater(len(parsed.field_tables), 0)
        self.assertGreater(len(parsed.transaction_codes), 0)

    def test_real_request_table_is_linked_to_json_sample_fields(self):
        table = self.parsed.table_by_index(2)

        self.assertEqual(FIELD_TABLE, table.kind)
        self.assertEqual("ZJSZ001 请求内容", table.title)
        self.assertEqual(24, table.row_count)
        self.assertIn("DATA", table.sample_field_names)
        self.assertIn("XingMing", table.sample_field_names)
        self.assertIn("DKD", table.sample_field_names)
        self.assertEqual(13, len(self.parsed.samples))
        self.assertTrue(
            all(sample.parse_error is None for sample in self.parsed.samples)
        )

    def test_header_classification_rules(self):
        self.assertEqual(
            FIELD_TABLE,
            classify_table(["序号", "字段名称", "数据类型", "是否必须"]),
        )
        self.assertEqual(CODE_TABLE, classify_table(["代码", "名称"]))
        self.assertEqual(CODE_TABLE, classify_table(["码", "名称", "备注"]))
        self.assertEqual(
            IRRELEVANT_TABLE, classify_table(["修订日期", "版本号", "审核人"])
        )
        self.assertEqual(
            IRRELEVANT_TABLE,
            classify_table(["参数", "说明", "其他", "备注", "值"]),
        )

    def test_field_header_aliases_require_name_and_one_other_role(self):
        name_aliases = (
            "字段名",
            "字段名称",
            "参数",
            "参数名",
            "参数名称",
            "名称",
            "字段",
            "节点属性",
        )
        type_aliases = ("数据类型", "类型", "字段类型", "参数类型")
        required_aliases = (
            "是否必须",
            "必须",
            "必填",
            "是否必填",
            "是否必要",
            "是否为必填",
            "必输",
        )
        for alias in name_aliases:
            with self.subTest(role="name", alias=alias):
                self.assertEqual(FIELD_TABLE, classify_table([alias, "数据类型"]))
        for alias in type_aliases:
            with self.subTest(role="type", alias=alias):
                self.assertEqual(FIELD_TABLE, classify_table(["字段名", alias]))
        for alias in required_aliases:
            with self.subTest(role="required", alias=alias):
                self.assertEqual(FIELD_TABLE, classify_table(["字段名", alias]))

        self.assertEqual(IRRELEVANT_TABLE, classify_table(["字段名", "说明"]))
        self.assertEqual(
            IRRELEVANT_TABLE,
            classify_table(["类型", "类型说明", "样例名称", "样例值"]),
        )
        self.assertEqual(
            CODE_TABLE,
            classify_table(["编码", "名称", "类型"]),
        )

    def test_second_row_field_header_is_selected_and_canonicalized(self):
        document = Document()
        table = document.add_table(rows=3, cols=3)
        table.cell(0, 0).merge(table.cell(0, 2)).text = "请求参数"
        for cell, value in zip(
            table.rows[1].cells,
            ("参数名称", "参数类型", "是否为必填"),
        ):
            cell.text = value
        for cell, value in zip(table.rows[2].cells, ("custNo", "String", "是")):
            cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(1, len(parsed.field_tables))
        parsed_table = parsed.field_tables[0]
        self.assertEqual(["字段名称", "数据类型", "是否必须"], parsed_table.headers)
        self.assertEqual(1, parsed_table.row_count)
        self.assertEqual(
            {
                "字段名称": "custNo",
                "数据类型": "String",
                "是否必须": "是",
            },
            parsed_table.records()[0],
        )

    def test_general_transaction_codes_require_strong_context(self):
        document = Document()
        cases = (
            ("省直查询接口（ZJSZ001）", "ZJSZ001"),
            ("合同查询接口（HTB108）", "HTB108"),
            ("综合查询（GHJK0001）", "GHJK0001"),
            ("纯数字交易接口（123456）", "123456"),
        )
        for index, (title, _code) in enumerate(cases):
            document.add_heading(title, level=2)
            document.add_heading("请求参数", level=3)
            table = document.add_table(rows=2, cols=2)
            table.rows[0].cells[0].text = "字段名"
            table.rows[0].cells[1].text = "类型"
            table.rows[1].cells[0].text = f"field{index}"
            table.rows[1].cells[1].text = "String"
            if index == 1:
                document.add_paragraph("处理说明：返回内容参考 HTB999 交易。")
                document.add_paragraph("示例日期 20181012，返回码 00000，长度 5000。")
                continued = document.add_table(rows=2, cols=2)
                continued.rows[0].cells[0].text = "字段名"
                continued.rows[0].cells[1].text = "类型"
                continued.rows[1].cells[0].text = "continuedField"
                continued.rows[1].cells[1].text = "String"
                document.add_heading("响应内容", level=3)
                response = document.add_table(rows=2, cols=2)
                response.rows[0].cells[0].text = "字段名"
                response.rows[0].cells[1].text = "类型"
                response.rows[1].cells[0].text = "result"
                response.rows[1].cells[1].text = "String"
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual([code for _title, code in cases], parsed.transaction_codes)
        self.assertEqual("HTB108", parsed.field_tables[2].interface_code)
        self.assertEqual("request", parsed.field_tables[2].direction)
        self.assertEqual("HTB108", parsed.field_tables[3].interface_code)
        self.assertEqual("response", parsed.field_tables[3].direction)

    def test_all_direction_terms_are_recognized_only_as_sections(self):
        document = Document()
        document.add_heading("方向测试接口（GHJK0001）", level=2)
        cases = (
            ("请求内容", "request"),
            ("请求参数", "request"),
            ("请求体", "request"),
            ("入参", "request"),
            ("输入", "request"),
            ("应答内容", "response"),
            ("响应内容", "response"),
            ("响应参数", "response"),
            ("出参", "response"),
            ("返回", "response"),
            ("应答", "response"),
        )
        for index, (heading, _direction) in enumerate(cases):
            document.add_heading(heading, level=3)
            table = document.add_table(rows=2, cols=2)
            table.rows[0].cells[0].text = "参数名"
            table.rows[0].cells[1].text = "参数类型"
            table.rows[1].cells[0].text = f"field{index}"
            table.rows[1].cells[1].text = "String"
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(
            [direction for _heading, direction in cases],
            [table.direction for table in parsed.field_tables],
        )

    def test_code_table_section_does_not_require_numbered_heading(self):
        document = Document()
        document.add_heading("数据字典", level=1)
        document.add_heading("证件码表", level=2)
        table = document.add_table(rows=2, cols=2)
        table.rows[0].cells[0].text = "编码"
        table.rows[0].cells[1].text = "说明"
        table.rows[1].cells[0].text = "01"
        table.rows[1].cells[1].text = "身份证"
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(1, len(parsed.code_tables))
        self.assertEqual("证件码表", parsed.code_tables[0].title)
        self.assertEqual(["编码", "名称"], parsed.code_tables[0].headers)
        self.assertEqual(
            {"编码": "01", "名称": "身份证"},
            parsed.code_tables[0].records()[0],
        )

    def test_unique_service_fallback_and_mixed_row_directions(self):
        document = Document()
        document.add_heading("获取基本信息接口", level=2)
        document.add_paragraph(
            "地址：http://host/openyw/gjjInfo/custinfoUcc?BankCode=XXX"
        )
        document.add_heading("请求参数", level=3)
        document.add_paragraph("<service>custinfoUcc</service>")
        document.add_heading("响应内容", level=3)
        table = document.add_table(rows=4, cols=3)
        for cell, value in zip(table.rows[0].cells, ("项目", "字段名", "必须")):
            cell.text = value
        for row, values in zip(
            table.rows[1:],
            (
                ("请求报文", "requestId", "Y"),
                ("响应报文", "resultCode", "Y"),
                ("", "resultMessage", ""),
            ),
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(["custinfoUcc"], parsed.transaction_codes)
        self.assertEqual(None, parsed.field_tables[0].direction)
        self.assertEqual(
            ["request", "response", "response"],
            parsed.field_tables[0].row_directions,
        )


class ContentHeaderInferenceTests(unittest.TestCase):
    def test_extended_headers_recognize_data_content(self):
        self.assertEqual(
            FIELD_TABLE,
            classify_table(["项目", "数据内容", "数据类型", "说明"]),
        )
        self.assertEqual(
            FIELD_TABLE,
            classify_table(["方向", "数据项", "数据格式", "备注说明"]),
        )

    def test_content_based_header_inference_for_unknown_wording(self):
        document = Document()
        document.add_heading("商贷查询接口（SL_LOAN_QUERY）", level=2)
        table = document.add_table(rows=4, cols=4)
        for cell, value in zip(
            table.rows[0].cells, ("项目", "要素名称", "取值类型", "补充说明")
        ):
            cell.text = value
        for row, values in zip(
            table.rows[1:],
            (
                ("输入", "身份证", "string(18)", ""),
                ("输出", "错误码", "String(2)", "00，表示有记录"),
                ("输出", "贷款唯一识别号", "String(50)", "识别借款人多笔贷款的唯一识别数据项"),
            ),
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(1, len(parsed.field_tables))
        headers = parsed.field_tables[0].headers
        self.assertIn("字段名称", headers)
        self.assertIn("数据类型", headers)
        self.assertIn("备注", headers)
        self.assertEqual(
            ["项目", "字段名称", "数据类型", "备注"],
            headers,
        )

    def test_content_inference_ignores_revision_table(self):
        document = Document()
        table = document.add_table(rows=3, cols=3)
        for cell, value in zip(table.rows[0].cells, ("修订日期", "版本号", "审核人")):
            cell.text = value
        for row, values in zip(
            table.rows[1:],
            (("2013-11-13", "1.0", "张三"), ("2014-01-01", "1.1", "李四")),
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(0, len(parsed.field_tables))
        self.assertEqual([0], parsed.skipped_table_indices)

    def test_semantic_columns_do_not_need_header_names_or_required_column(self):
        document = Document()
        document.add_heading("语义字段接口（SEM001）", level=2)
        document.add_heading("请求参数", level=3)
        table = document.add_table(rows=3, cols=4)
        for cell, value in zip(
            table.rows[0].cells, ("列一", "列二", "列三", "列四")
        ):
            cell.text = value
        for row, values in zip(
            table.rows[1:],
            (
                ("输入", "身份证号", "String(18)", "证件号码"),
                ("输入", "姓名", "日期", "借款人姓名"),
            ),
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(1, len(parsed.field_tables))
        table_result = parsed.field_tables[0]
        self.assertEqual("字段名称", table_result.headers[1])
        self.assertEqual("数据类型", table_result.headers[2])
        self.assertEqual("身份证号", table_result.rows[0][1])

    def test_content_inference_does_not_misclassify_code_table(self):
        document = Document()
        document.add_heading("数据字典", level=1)
        document.add_heading("证件码表", level=2)
        table = document.add_table(rows=3, cols=2)
        for cell, value in zip(table.rows[0].cells, ("编码", "说明")):
            cell.text = value
        for row, values in zip(
            table.rows[1:], (("01", "身份证"), ("02", "护照"))
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(1, len(parsed.code_tables))
        self.assertEqual(0, len(parsed.field_tables))

    def test_unrecognized_table_is_retained(self):
        document = Document()
        table = document.add_table(rows=3, cols=2)
        for cell, value in zip(table.rows[0].cells, ("A", "B")):
            cell.text = value
        for row, values in zip(table.rows[1:], (("x1", "y1"), ("x2", "y2"))):
            for cell, value in zip(row.cells, values):
                cell.text = value
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(0, len(parsed.tables))
        self.assertEqual([0], parsed.skipped_table_indices)
        self.assertEqual(1, len(parsed.unrecognized_tables))
        self.assertEqual(["A", "B"], parsed.unrecognized_tables[0].headers)
        self.assertEqual("未识别表", parsed.unrecognized_tables[0].kind_label)


class MessageEnvelopeParsingTests(unittest.TestCase):
    """报文头/报文体结构与无报文头扁平分组的兼容性。"""

    def _add_table(self, document, header, rows):
        table = document.add_table(rows=len(rows) + 1, cols=len(header))
        for cell, value in zip(table.rows[0].cells, header):
            cell.text = value
        for row, values in zip(table.rows[1:], rows):
            for cell, value in zip(row.cells, values):
                cell.text = value
        return table

    def _enveloped_document(self) -> bytes:
        document = Document()
        document.add_heading("报文接口规范", level=1)
        document.add_paragraph(
            "输入格式为其它系统发送给结算应用系统的报文格式，输出格式为结算应用系统"
            "发送给其它系统的报文格式。"
        )
        document.add_heading("报文头", level=3)
        document.add_heading("报文格式(结算应用系统输出，中心输入)", level=4)
        self._add_table(
            document,
            ("节点", "字段名称", "中文描述", "数据类型", "是否必须"),
            [("HEAD", "TxCode", "交易码", "Char(7)", "M")],
        )
        document.add_heading("报文格式(中心输出，结算应用系统输入)", level=4)
        self._add_table(
            document,
            ("节点", "字段名称", "中文描述", "数据类型", "是否必须"),
            [("HEAD", "RtnCode", "返回码", "Char(20)", "M")],
        )
        document.add_heading("报文体", level=3)
        document.add_heading("商贷查询(BDC163)", level=4)
        document.add_heading("报文格式(结算应用系统输出，中心输入)", level=5)
        self._add_table(
            document,
            ("节点", "字段名称", "中文描述", "数据类型", "是否必须"),
            [("BODY", "EmpName", "职工姓名", "Char(30)", "M")],
        )
        document.add_heading("报文格式(中心输出，结算应用系统输入)", level=5)
        self._add_table(
            document,
            ("节点", "字段名称", "中文描述", "数据类型", "是否必须"),
            [("BODY", "AppPrStatus", "处理状态", "Char(1)", "M")],
        )
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()

    def test_message_head_and_body_sections_are_recognized(self):
        parsed = parse_docx(self._enveloped_document())

        self.assertEqual(4, len(parsed.field_tables))
        head_request, head_response, body_request, body_response = (
            parsed.field_tables
        )
        self.assertEqual(("HEAD", "request"), (head_request.section, head_request.direction))
        self.assertEqual(("HEAD", "response"), (head_response.section, head_response.direction))
        self.assertIsNone(head_request.interface_code)
        self.assertEqual(("BODY", "request"), (body_request.section, body_request.direction))
        self.assertEqual(("BODY", "response"), (body_response.section, body_response.direction))
        self.assertEqual("BDC163", body_request.interface_code)
        self.assertEqual("BDC163", body_response.interface_code)
        self.assertEqual(
            ["TxCode"], [row["字段名称"] for row in head_request.records()]
        )

    def test_flat_document_without_message_head_keeps_row_directions(self):
        document = Document()
        document.add_heading("查询接口(FLAT001)", level=2)
        document.add_heading("请求参数", level=3)
        self._add_table(
            document,
            ("参数名", "参数含义", "类型", "是否必须"),
            [("token", "令牌", "String", "是")],
        )
        document.add_heading("响应参数", level=3)
        self._add_table(
            document,
            ("元素名", "含义", "类型", "备注"),
            [("status", "状态", "String", "00 成功")],
        )
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        request, response = parsed.field_tables
        self.assertIsNone(request.section)
        self.assertIsNone(response.section)
        self.assertEqual("request", request.direction)
        self.assertEqual("response", response.direction)


class SectionScopedTransactionTests(unittest.TestCase):
    """没有交易码列的字段表应继承所在章节的交易码与方向。"""

    def _add_table(self, document, header, rows):
        table = document.add_table(rows=len(rows) + 1, cols=len(header))
        for cell, value in zip(table.rows[0].cells, header):
            cell.text = value
        for row, values in zip(table.rows[1:], rows):
            for cell, value in zip(row.cells, values):
                cell.text = value
        return table

    def _sectioned_document(self) -> bytes:
        document = Document()
        document.add_paragraph("五、消息定义")
        document.add_paragraph("·5.2 消息类型（Message Type）")
        self._add_table(
            document,
            ("字段名", "字节数", "类型", "描述"),
            [("Message Type", "4", "ascii string", "消息类型(十六进制数字字符串)")],
        )
        document.add_paragraph("六、专户管理系统消息定义")
        document.add_paragraph("·6.1.1 PRICP 通知 BANK 获取工资专户开户申请（2132）")
        document.add_paragraph("·6.1.1.1 请求数据包")
        self._add_table(
            document,
            ("参数名称", "类型", "长度", "必填", "说明"),
            [("ReqCode", "string", "50", "是", "申请单编号")],
        )
        document.add_paragraph("·6.1.1.2 应答数据包")
        self._add_table(
            document,
            ("参数名称", "类型", "最大长度", "说明"),
            [("Msg", "string", "50", "消息描述")],
        )
        document.add_paragraph("·5.6.4 对账请求数据（ReqCheck）")
        self._add_table(
            document,
            ("参数名称", "类型", "长度", "必填", "说明"),
            [("ReqDate", "string", "30", "是", "对账日期")],
        )
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()

    def test_bullet_section_headings_scope_tables_to_transaction(self):
        parsed = parse_docx(self._sectioned_document())

        by_code = {(table.interface_code, table.direction) for table in parsed.field_tables}
        self.assertIn(("2132", "request"), by_code)
        self.assertIn(("2132", "response"), by_code)
        self.assertIn(("ReqCheck", "request"), by_code)

    def test_frame_section_keeps_table_unbound(self):
        parsed = parse_docx(self._sectioned_document())

        frame_table = next(
            table
            for table in parsed.field_tables
            if table.rows and table.rows[0][0] == "Message Type"
        )
        self.assertIsNone(frame_table.interface_code)
        self.assertIsNone(frame_table.direction)

    def test_generic_definition_heading_is_not_a_transaction_code(self):
        document = Document()
        document.add_paragraph("·5.6.2 一般性请求数据（ReqCodeInfo）")
        self._add_table(
            document,
            ("参数名称", "类型", "长度", "必填", "说明"),
            [("ReqCode", "string", "50", "是", "申请单编号")],
        )
        buffer = BytesIO()
        document.save(buffer)

        parsed = parse_docx(buffer.getvalue())

        self.assertEqual(1, len(parsed.field_tables))
        self.assertIsNone(parsed.field_tables[0].interface_code)


if __name__ == "__main__":
    unittest.main()
