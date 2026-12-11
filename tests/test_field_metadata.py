from __future__ import annotations

import unittest

from ir_pipeline.extractor import _normalize_field_item, _structured_field


def _field(row: dict[str, str]) -> dict:
    return _structured_field(row, {}, None, "2132", "request")


class StructuredFieldMetadataTests(unittest.TestCase):
    def test_length_column_fills_missing_type_length(self) -> None:
        field = _field(
            {
                "字段名称": "AcctName",
                "数据类型": "字符型",
                "长度": "60",
                "是否必须": "是",
                "中文描述": "账户名称",
            }
        )

        self.assertEqual(
            {"documentType": "字符型", "targetType": "STRING", "length": 60},
            field["type"],
        )
        self.assertTrue(field["required"])
        self.assertNotIn("requiredWhen", field)

    def test_explicit_type_length_wins_over_length_column(self) -> None:
        field = _field(
            {
                "字段名称": "AcctName",
                "数据类型": "Char(32)",
                "长度": "60",
                "是否必须": "是",
                "中文描述": "账户名称",
            }
        )

        self.assertEqual(32, field["type"]["length"])

    def test_decimal_precision_and_scale_come_from_precision_column(self) -> None:
        field = _field(
            {
                "字段名称": "Amount",
                "数据类型": "Number",
                "精度": "18,2",
                "是否必须": "是",
                "中文描述": "交易金额",
            }
        )

        self.assertEqual("DECIMAL", field["type"]["targetType"])
        self.assertEqual(18, field["type"]["precision"])
        self.assertEqual(2, field["type"]["scale"])

    def test_non_numeric_length_is_ignored(self) -> None:
        field = _field(
            {
                "字段名称": "AcctName",
                "数据类型": "字符型",
                "长度": "最长60字节",
                "是否必须": "是",
                "中文描述": "账户名称",
            }
        )

        self.assertNotIn("length", field["type"])

    def test_conditional_required_cell_becomes_required_when(self) -> None:
        field = _field(
            {
                "字段名称": "PayMode",
                "数据类型": "字符型",
                "是否必须": "条件必填",
                "中文描述": "支付方式",
            }
        )

        self.assertFalse(field["required"])
        self.assertEqual("条件必填", field["requiredWhen"])

    def test_conditional_required_note_becomes_required_when(self) -> None:
        field = _field(
            {
                "字段名称": "PayMode",
                "数据类型": "字符型",
                "是否必须": "否",
                "中文描述": "支付方式",
                "备注": "当交易类型为01时必填",
            }
        )

        self.assertFalse(field["required"])
        self.assertEqual("当交易类型为01时必填", field["requiredWhen"])

    def test_plain_required_value_has_no_required_when(self) -> None:
        field = _field(
            {
                "字段名称": "PayMode",
                "数据类型": "字符型",
                "是否必须": "否",
                "中文描述": "支付方式",
                "备注": "取值见码表",
            }
        )

        self.assertFalse(field["required"])
        self.assertNotIn("requiredWhen", field)

    def test_note_enum_is_structured_on_the_field(self) -> None:
        field = _field(
            {
                "字段名称": "Status",
                "数据类型": "Char(1)",
                "是否必须": "是",
                "中文描述": "状态",
                "备注": "0-未确认；1-已确认",
            }
        )

        self.assertEqual(
            [
                {"code": "0", "meaning": "未确认"},
                {"code": "1", "meaning": "已确认"},
            ],
            field["enumValues"],
        )

    def test_description_enum_is_used_when_note_is_empty(self) -> None:
        field = _field(
            {
                "字段名称": "PayType",
                "数据类型": "Char(2)",
                "是否必须": "是",
                "中文描述": "支付类型：01-转账，02-现金",
            }
        )

        self.assertEqual(
            [
                {"code": "01", "meaning": "转账"},
                {"code": "02", "meaning": "现金"},
            ],
            field["enumValues"],
        )

    def test_object_field_never_gets_inline_enum(self) -> None:
        field = _field(
            {
                "字段名称": "Detail",
                "数据类型": "Object",
                "是否必须": "是",
                "中文描述": "明细",
                "备注": "0-未确认；1-已确认",
            }
        )

        self.assertNotIn("enumValues", field)

    def test_normalizer_accepts_and_dedupes_enum_values(self) -> None:
        normalized = _normalize_field_item(
            {
                "name": "Status",
                "description": "状态",
                "type": {"documentType": "Char(1)"},
                "required": True,
                "enumValues": [
                    {"code": "0", "meaning": "未确认"},
                    {"code": "0", "meaning": "未确认"},
                    {"code": "1", "meaning": "已确认"},
                ],
            },
            "requestFields[0]",
        )

        self.assertEqual(
            [
                {"code": "0", "meaning": "未确认"},
                {"code": "1", "meaning": "已确认"},
            ],
            normalized["enumValues"],
        )


if __name__ == "__main__":
    unittest.main()
