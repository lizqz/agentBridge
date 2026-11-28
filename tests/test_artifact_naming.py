from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_pipeline.decision import _artifact_names


def _partial(transactions, endpoints):
    codes = [item["transactionCode"] for item in transactions]
    return {
        "transactions": transactions,
        "fieldTables": [
            {
                "transactionCode": code,
                "requestFields": [],
                "responseFields": [],
            }
            for code in codes
        ],
        "communications": [
            {
                "transactionCodes": [code],
                "http": {"endpointPath": endpoints[code]},
            }
            for code in codes
            if code in endpoints
        ],
    }


class ArtifactNamingTests(unittest.TestCase):
    def test_http_route_names_and_conflicts(self):
        transactions = [
            {
                "transactionCode": "A_QUERY",
                "transactionName": "A查询",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            },
            {
                "transactionCode": "B_QUERY",
                "transactionName": "B查询",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            },
        ]

        names = _artifact_names(
            _partial(transactions, {"A_QUERY": "/a/query", "B_QUERY": "/b/query"})
        )

        self.assertEqual(["Query", "BQuery"], [item["classBaseName"] for item in names])
        self.assertEqual(
            ["QueryRequest", "BQueryRequest"],
            [item["requestClassName"] for item in names],
        )

    def test_transaction_code_keeps_existing_naming(self):
        transactions = [
            {
                "transactionCode": "ZJSZ001",
                "transactionName": "查询",
                "entryType": "HTTP",
                "identifierSource": "TRANSACTION_CODE",
            }
        ]

        names = _artifact_names(_partial(transactions, {}))

        self.assertEqual("Zjsz001", names[0]["classBaseName"])

    def test_identical_route_gets_stable_suffix(self):
        transactions = [
            {
                "transactionCode": "Q_1",
                "transactionName": "一",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            },
            {
                "transactionCode": "Q1",
                "transactionName": "二",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            },
        ]

        names = _artifact_names(
            _partial(transactions, {"Q_1": "/x/query", "Q1": "/x/query"})
        )

        self.assertEqual(["Query", "XQuery"], [item["classBaseName"] for item in names])

    def test_java_keyword_method_name_is_escaped(self):
        transactions = [
            {
                "transactionCode": "RETURN",
                "transactionName": "单笔按时间段获取还贷数据",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            }
        ]

        names = _artifact_names(_partial(transactions, {"RETURN": "/xxx/return"}))

        self.assertEqual("Return", names[0]["classBaseName"])
        self.assertEqual("doReturn", names[0]["apiMethodName"])
        self.assertNotEqual("return", names[0]["apiMethodName"])

    def test_escaped_method_names_are_deduplicated(self):
        transactions = [
            {
                "transactionCode": "RETURN",
                "transactionName": "一",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            },
            {
                "transactionCode": "DO_RETURN",
                "transactionName": "二",
                "entryType": "HTTP",
                "identifierSource": "HTTP_ROUTE",
            },
        ]

        names = _artifact_names(
            _partial(transactions, {"RETURN": "/x/return", "DO_RETURN": "/x/do-return"})
        )

        methods = [item["apiMethodName"] for item in names]
        self.assertEqual(len(methods), len(set(methods)))
        self.assertEqual(["doReturn", "doReturn2"], methods)


if __name__ == "__main__":
    unittest.main()