from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from ir_pipeline.confirmation import (
    ConfirmationError,
    ConfirmationValidationError,
    apply_pending_correction,
    export_confirmed_ir,
    load_confirmation_artifact,
    parse_group_texts,
    prepare_ir_for_automatic_confirmation,
    validate_confirmed_ir,
)

ROOT = Path(__file__).resolve().parents[1]
EXTRACTION_PATH = ROOT / "generated" / "example-node1-extraction.json"


class IrHumanConfirmationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.artifact = json.loads(EXTRACTION_PATH.read_text(encoding="utf-8"))
        self.partial_ir = copy.deepcopy(self.artifact["partialIr"])

    def test_loads_node1_artifact_and_validates_first_five_groups(self) -> None:
        partial_ir, pending = load_confirmation_artifact(EXTRACTION_PATH)

        self.assertEqual([], pending)
        self.assertEqual(self.partial_ir, validate_confirmed_ir(partial_ir))

    def test_applies_each_pending_group_correction_before_export(self) -> None:
        expected_code_tables = copy.deepcopy(self.partial_ir["codeTables"])
        incomplete = copy.deepcopy(self.partial_ir)
        incomplete["codeTables"] = []
        pending = [
            {
                "path": "$.codeTables",
                "taskId": "codeTables",
                "status": "待人工确认",
                "reason": "模型未返回合法码表",
                "attempts": 3,
            }
        ]

        corrected, remaining = apply_pending_correction(
            incomplete, pending, 0, expected_code_tables
        )

        self.assertEqual([], remaining)
        self.assertEqual(expected_code_tables, corrected["codeTables"])
        self.assertEqual(corrected, validate_confirmed_ir(corrected))

    def test_field_table_pending_path_requires_a_complete_matching_table(self) -> None:
        expected_table = copy.deepcopy(self.partial_ir["fieldTables"][0])
        incomplete = copy.deepcopy(self.partial_ir)
        incomplete["fieldTables"] = []
        pending = [{"path": "$.fieldTables[TX_A]", "taskId": "fieldTables:TX_A"}]

        with self.assertRaises(ConfirmationError):
            apply_pending_correction(
                incomplete,
                pending,
                0,
                {**expected_table, "transactionCode": "OTHER"},
            )

        corrected, remaining = apply_pending_correction(
            incomplete, pending, 0, expected_table
        )
        self.assertEqual([], remaining)
        self.assertEqual([expected_table], corrected["fieldTables"])

    def test_illegal_manual_edit_cannot_bypass_predecision_validation(self) -> None:
        invalid = copy.deepcopy(self.partial_ir)
        invalid["transactions"][0]["entryType"] = "UNKNOWN"

        with self.assertRaises(ConfirmationValidationError) as context:
            validate_confirmed_ir(invalid)

        self.assertTrue(context.exception.failures)

    def test_automatic_confirmation_fills_missing_optional_review_groups(self) -> None:
        incomplete = {
            "irVersion": "1.0.0",
            "transactions": [
                {
                    "transactionCode": "TX_AUTO",
                    "transactionName": "自动生成示例",
                    "entryType": "HTTP",
                }
            ],
            "fieldTables": [],
            "codeTables": [],
            "cryptography": {},
            "communications": [],
        }

        confirmed, defaults = prepare_ir_for_automatic_confirmation(incomplete)

        self.assertEqual("HTTP", confirmed["transactions"][0]["entryType"])
        self.assertEqual([], confirmed["fieldTables"][0]["requestFields"])
        self.assertEqual([], confirmed["fieldTables"][0]["responseFields"])
        self.assertEqual("NONE", confirmed["cryptography"]["policies"][0]["schemeId"])
        self.assertEqual("UTF-8", confirmed["communications"][0]["characterEncoding"])
        self.assertEqual("/api/tx_auto", confirmed["communications"][0]["http"]["endpointPath"])
        self.assertGreaterEqual(len(defaults), 5)
        self.assertEqual(confirmed, validate_confirmed_ir(confirmed))

    def test_automatic_confirmation_requires_an_explicit_entry_type(self) -> None:
        incomplete = {
            "irVersion": "1.0.0",
            "transactions": [
                {
                    "transactionCode": "TX_NEEDS_ENTRY",
                    "transactionName": "入口待确认",
                }
            ],
            "fieldTables": [],
            "codeTables": [],
            "cryptography": {},
            "communications": [],
        }

        with self.assertRaisesRegex(ConfirmationError, "请先确认.*入口类型"):
            prepare_ir_for_automatic_confirmation(incomplete)

    def test_automatic_confirmation_preserves_extracted_values_and_fills_encoding(self) -> None:
        incomplete = copy.deepcopy(self.partial_ir)
        original_endpoint = incomplete["communications"][0]["http"]["endpointPath"]
        incomplete["communications"][0].pop("characterEncoding")

        confirmed, defaults = prepare_ir_for_automatic_confirmation(incomplete)

        self.assertEqual("UTF-8", confirmed["communications"][0]["characterEncoding"])
        self.assertEqual(original_endpoint, confirmed["communications"][0]["http"]["endpointPath"])
        self.assertIn("交易 TX_A 的字符编码采用 UTF-8", defaults)

    def test_automatic_confirmation_still_requires_a_transaction_code(self) -> None:
        incomplete = {
            "transactions": [{"transactionName": "无法定位交易"}],
            "fieldTables": [],
            "codeTables": [],
            "cryptography": {},
            "communications": [],
        }

        with self.assertRaisesRegex(ConfirmationError, "缺少有效交易码"):
            prepare_ir_for_automatic_confirmation(incomplete)

    def test_group_editors_parse_and_export_a_schema_valid_ir(self) -> None:
        texts = {
            key: json.dumps(self.partial_ir[key], ensure_ascii=False)
            for key in (
                "transactions",
                "fieldTables",
                "codeTables",
                "cryptography",
                "communications",
            )
        }
        parsed = parse_group_texts(texts)
        with tempfile.TemporaryDirectory(prefix="confirmed-ir-") as temp_dir:
            output = export_confirmed_ir(parsed, Path(temp_dir) / "confirmed-ir.json")
            exported = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual(self.partial_ir, exported)


if __name__ == "__main__":
    unittest.main()
