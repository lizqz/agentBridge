from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_engine.common import (  # noqa: E402
    COMMON_RESULT_TABLE,
    code_tables_for_generation,
    referenced_code_tables,
)
from ir_engine.generator import generate_project  # noqa: E402
from ir_engine.rendering import response_initializer_lines  # noqa: E402

IR_PATH = ROOT / "ir/example-ir.json"


def _fields() -> list[dict]:
    return [
        {
            "name": "retCode",
            "description": "返回码",
            "type": {
                "documentType": "Char(16)",
                "targetType": "STRING",
                "length": 16,
            },
            "required": False,
            "codeDimension": "GET_TOKEN_RET_CODE",
        },
        {
            "name": "retMsg",
            "description": "返回信息",
            "type": {
                "documentType": "Char(128)",
                "targetType": "STRING",
                "length": 128,
            },
            "required": False,
        },
        {
            "name": "status",
            "description": "状态",
            "type": {"documentType": "int", "targetType": "INTEGER"},
            "required": False,
            "codeDimension": "LOAN_STATUS",
        },
        {
            "name": "bankCode",
            "description": "银行代码",
            "type": {
                "documentType": "Char(16)",
                "targetType": "STRING",
                "length": 16,
            },
            "required": False,
        },
        {
            "name": "message",
            "description": "说明",
            "type": {
                "documentType": "Char(128)",
                "targetType": "STRING",
                "length": 128,
            },
            "required": False,
        },
    ]


_TABLES = [
    {
        "codeSetId": "getToken_retCode",
        "dimensionName": "GET_TOKEN_RET_CODE",
        "dimensionDescription": "getToken retCode 返回码",
        "codeSetRole": "TARGET",
        "scope": "TRANSACTION",
        "transactionCodes": ["getToken"],
        "values": [
            {"code": "0", "meaning": "调用成功"},
            {"code": "1001", "meaning": "用户信息校验异常"},
        ],
    },
    {
        "codeSetId": "loan_status",
        "dimensionName": "LOAN_STATUS",
        "dimensionDescription": "loan status 返回码",
        "codeSetRole": "TARGET",
        "scope": "TRANSACTION",
        "transactionCodes": ["loan"],
        "values": [
            {"code": "0", "meaning": "查询成功"},
            {"code": "1", "meaning": "查询失败"},
        ],
    },
    COMMON_RESULT_TABLE,
]


class ResultDefaultTests(unittest.TestCase):
    def test_public_result_table_is_always_generated_once(self) -> None:
        ir = {"fieldTables": [], "codeTables": []}

        tables = code_tables_for_generation(ir)

        self.assertEqual(["COMMON_RESULT"], [item["codeSetId"] for item in tables])
        self.assertEqual(
            [("000000", "成功"), ("999999", "失败")],
            [(item["code"], item["meaning"]) for item in tables[0]["values"]],
        )
        self.assertEqual(tables, code_tables_for_generation(ir))
        self.assertEqual([], referenced_code_tables(ir))

    def test_transaction_target_table_wins_and_public_table_is_fallback(self) -> None:
        lines = "\n".join(
            response_initializer_lines(_fields(), _TABLES, "getToken")
        )

        self.assertIn('response.setRetCode("0");', lines)
        self.assertIn('response.setRetMsg("成功");', lines)
        self.assertNotIn("BankCode", lines)

        loan_lines = "\n".join(
            response_initializer_lines(_fields(), _TABLES, "loan")
        )
        self.assertIn("response.setStatus(0);", loan_lines)

        fallback = [dict(field) for field in _fields() if field["name"] == "retCode"]
        fallback[0].pop("codeDimension")
        self.assertIn(
            'response.setRetCode("000000");',
            "\n".join(response_initializer_lines(fallback, [], "getToken")),
        )

    def test_generated_manager_and_code_enum_contain_defaults(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        ir.setdefault("generationDecisions", {})["emitterProfile"] = "spring-boot"
        table = ir["fieldTables"][0]
        code_field = copy.deepcopy(table["responseFields"][0])
        code_field.update(_fields()[0])
        message_field = copy.deepcopy(code_field)
        message_field.update({"name": "retMsg", "description": "返回信息"})
        message_field.pop("codeDimension", None)
        table["responseFields"] = [
            *table["responseFields"],
            code_field,
            message_field,
        ]
        result_table = copy.deepcopy(_TABLES[0])
        result_table["transactionCodes"] = [table["transactionCode"]]
        ir["codeTables"] = [*ir["codeTables"], result_table]

        with tempfile.TemporaryDirectory(prefix="result-defaults-") as temporary:
            ir_path = Path(temporary) / "ir.json"
            ir_path.write_text(json.dumps(ir, ensure_ascii=False), encoding="utf-8")
            out = Path(temporary) / "project"
            generate_project(ir_path, out, profile="spring-boot")

            manager = next(out.rglob("*Manager.java")).read_text(encoding="utf-8")
            self.assertIn('response.setRetCode("0");', manager)
            self.assertIn('response.setRetMsg("成功");', manager)

            enum_source = next(out.rglob("GeneratedCodeEnum.java")).read_text(
                encoding="utf-8"
            )
            self.assertIn("COMMON_RESULT", enum_source)
            self.assertIn('"000000"', enum_source)
            self.assertIn('"999999"', enum_source)


if __name__ == "__main__":
    unittest.main()