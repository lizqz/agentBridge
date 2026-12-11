from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_pipeline.confirmation import (  # noqa: E402
    actionable_pending,
    prune_stale_pending,
)
from ir_pipeline.validation import reference_integrity_errors  # noqa: E402
from webapp.confirmation_forms import (  # noqa: E402
    reconcile_transaction_code_changes,
    reconcile_transaction_code_changes_with_summary,
)


def _binding(code: str) -> dict:
    return {
        "communicationId": f"{code}_COMMUNICATION",
        "transactionCodes": [code],
        "entryType": "HTTP",
        "messageFormat": "JSON",
        "characterEncoding": "UTF-8",
        "routingStrategy": "METHOD_LEVEL",
        "http": {
            "method": "POST",
            "endpointPath": f"/gjj/{code}",
            "contentType": "application/json",
        },
    }


def _ir() -> dict:
    return {
        "transactions": [
            {
                "transactionCode": "getToken",
                "transactionName": "token 生成接口",
                "entryType": "HTTP",
            },
            {
                "transactionCode": "query",
                "transactionName": "城市更新项目信息查询接口",
                "entryType": "HTTP",
            },
            {
                "transactionCode": "loan",
                "transactionName": "项目专项贷款信息报送接口",
                "entryType": "HTTP",
            },
        ],
        "fieldTables": [
            {"transactionCode": "getToken", "requestFields": [], "responseFields": []},
            {"transactionCode": "query", "requestFields": [], "responseFields": []},
            {"transactionCode": "loan", "requestFields": [], "responseFields": []},
        ],
        "codeTables": [
            {
                "codeSetId": "loan_status",
                "dimensionName": "LOAN_STATUS",
                "codeSetRole": "TARGET",
                "scope": "TRANSACTION",
                "transactionCodes": ["loan"],
                "values": [],
            }
        ],
        "cryptography": {
            "policies": [{"transactionCode": "loan", "schemeId": "NONE"}]
        },
        "communications": [
            _binding("getToken"),
            _binding("query"),
            _binding("loan"),
        ],
    }


class TransactionCodeReconcileTests(unittest.TestCase):
    def test_rename_keeps_bindings_and_rewrites_references(self) -> None:
        previous = _ir()
        candidate = copy.deepcopy(previous)
        candidate["transactions"][2]["transactionCode"] = "loanProject"

        result = reconcile_transaction_code_changes(previous, candidate)

        self.assertEqual(
            ["getToken", "query", "loanProject"],
            [item["transactionCode"] for item in result["transactions"]],
        )
        self.assertEqual(
            ["getToken", "query", "loanProject"],
            [
                item["communicationId"].replace("_COMMUNICATION", "")
                for item in result["communications"]
            ],
        )
        self.assertEqual(
            ["getToken", "query", "loanProject"],
            [item["transactionCode"] for item in result["fieldTables"]],
        )
        self.assertEqual(
            ["loanProject"], result["codeTables"][0]["transactionCodes"]
        )
        self.assertEqual(
            ["loanProject"],
            [
                item["transactionCode"]
                for item in result["cryptography"]["policies"]
            ],
        )
        self.assertEqual([], reference_integrity_errors(result))

    def test_rename_does_not_duplicate_binding(self) -> None:
        previous = _ir()
        candidate = copy.deepcopy(previous)
        candidate["transactions"][2]["transactionCode"] = "loanProject"

        result = reconcile_transaction_code_changes(previous, candidate)

        matched = [
            item
            for item in result["communications"]
            if "loanProject" in item["transactionCodes"]
        ]
        self.assertEqual(1, len(matched))
        self.assertFalse(
            any(
                "loan" in item["transactionCodes"]
                for item in result["communications"]
            )
        )

    def test_delete_drops_orphan_bindings_and_references(self) -> None:
        previous = _ir()
        candidate = copy.deepcopy(previous)
        candidate["transactions"] = candidate["transactions"][:2]

        result = reconcile_transaction_code_changes(previous, candidate)

        self.assertEqual(
            ["getToken", "query"],
            [item["transactionCode"] for item in result["fieldTables"]],
        )
        self.assertEqual([], result["cryptography"]["policies"])
        self.assertEqual([], result["codeTables"][0]["transactionCodes"])
        self.assertEqual(
            ["getToken", "query"],
            sorted(
                {
                    code
                    for item in result["communications"]
                    for code in item["transactionCodes"]
                }
            ),
        )
        self.assertEqual([], reference_integrity_errors(result))

    def test_code_and_name_change_is_treated_as_delete(self) -> None:
        previous = _ir()
        candidate = copy.deepcopy(previous)
        candidate["transactions"][2]["transactionCode"] = "loanProject"
        candidate["transactions"][2]["transactionName"] = "改名后的贷款接口"

        result = reconcile_transaction_code_changes(previous, candidate)

        self.assertFalse(
            any(
                {"loan", "loanProject"} & set(item["transactionCodes"])
                for item in result["communications"]
            )
        )
        self.assertEqual([], reference_integrity_errors(result))

    def test_reference_integrity_reports_unknown_code(self) -> None:
        ir = _ir()
        ir["transactions"][2]["transactionCode"] = "loanProject"

        errors = reference_integrity_errors(ir)

        self.assertTrue(
            any("communications 引用未知交易: loan" in item for item in errors)
        )
        self.assertTrue(
            any("fieldTables 引用未知交易: loan" in item for item in errors)
        )
        self.assertTrue(
            any("码表 loan_status 引用未知交易: loan" in item for item in errors)
        )

    def test_reference_integrity_allows_incomplete_groups(self) -> None:
        ir = _ir()
        ir["fieldTables"] = ir["fieldTables"][:1]
        ir["communications"] = ir["communications"][:1]
        ir["cryptography"]["policies"] = []
        ir["codeTables"] = []

        self.assertEqual([], reference_integrity_errors(ir))


    def test_change_summary_reports_rename_and_delete_counts(self) -> None:
        previous = _ir()
        renamed = copy.deepcopy(previous)
        renamed["transactions"][2]["transactionCode"] = "loanProject"

        _, rename_summary = reconcile_transaction_code_changes_with_summary(
            previous, renamed
        )

        self.assertEqual({"loan": "loanProject"}, rename_summary["renamed"])
        self.assertEqual([], rename_summary["removed"])
        self.assertEqual(
            {"renamed": 1, "removed": 0},
            rename_summary["affected"]["fieldTables"],
        )
        self.assertEqual(
            {"rewritten": 1, "droppedCodes": 0},
            rename_summary["affected"]["codeTables"],
        )
        self.assertEqual(
            {"renamed": 1, "removed": 0},
            rename_summary["affected"]["policies"],
        )
        self.assertEqual(
            {"renamed": 1, "removed": 0, "idsRewritten": 1},
            rename_summary["affected"]["communications"],
        )

        deleted = copy.deepcopy(previous)
        deleted["transactions"] = deleted["transactions"][:2]
        _, delete_summary = reconcile_transaction_code_changes_with_summary(
            previous, deleted
        )

        self.assertEqual([], delete_summary["renamed"])
        self.assertEqual(["loan"], delete_summary["removed"])
        self.assertEqual(
            {"renamed": 0, "removed": 1},
            delete_summary["affected"]["fieldTables"],
        )
        self.assertEqual(
            {"rewritten": 1, "droppedCodes": 1},
            delete_summary["affected"]["codeTables"],
        )
        self.assertEqual(
            {"renamed": 0, "removed": 1},
            delete_summary["affected"]["policies"],
        )
        self.assertEqual(
            {"renamed": 0, "removed": 1, "idsRewritten": 0},
            delete_summary["affected"]["communications"],
        )

    def test_change_summary_is_empty_without_code_changes(self) -> None:
        previous = _ir()
        unchanged = copy.deepcopy(previous)

        _, summary = reconcile_transaction_code_changes_with_summary(
            previous, unchanged
        )

        self.assertEqual({}, summary["renamed"])
        self.assertEqual([], summary["removed"])


    def test_stale_field_table_pending_is_pruned_after_rename(self) -> None:
        previous = _ir()
        renamed = copy.deepcopy(previous)
        renamed["transactions"][2]["transactionCode"] = "loanProject"
        reconciled = reconcile_transaction_code_changes(previous, renamed)
        pending = [
            {"taskId": "fieldTables:getToken", "path": "$.fieldTables[getToken]"},
            {"taskId": "fieldTables:loan", "path": "$.fieldTables[loan]"},
            {"taskId": "communications", "path": "$.communications"},
        ]

        pruned = prune_stale_pending(reconciled, pending)

        self.assertEqual(
            ["fieldTables:getToken", "communications"],
            [item["taskId"] for item in pruned],
        )
        self.assertEqual(2, len(actionable_pending(pruned)))

    def test_only_stale_pending_unblocks_continue(self) -> None:
        previous = _ir()
        renamed = copy.deepcopy(previous)
        renamed["transactions"][2]["transactionCode"] = "loanProject"
        reconciled = reconcile_transaction_code_changes(previous, renamed)
        pending = [
            {"taskId": "fieldTables:loan", "path": "$.fieldTables[loan]"},
        ]

        pruned = prune_stale_pending(reconciled, pending)

        self.assertEqual([], pruned)
        self.assertEqual([], actionable_pending(pruned))

    def test_stale_pending_prune_keeps_unknown_groups(self) -> None:
        previous = _ir()
        pending = [
            {"taskId": "unknownGroup:loan", "path": "$.unknownGroup[loan]"},
        ]

        pruned = prune_stale_pending(previous, pending)

        self.assertEqual(["unknownGroup:loan"], [item["taskId"] for item in pruned])


if __name__ == "__main__":
    unittest.main()