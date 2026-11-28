from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_engine.validator import _check_http_route_identifiers


class HttpRouteValidationTests(unittest.TestCase):
    def test_missing_endpoint_and_wrong_routing(self):
        ir = {
            "transactions": [
                {"transactionCode": "QUERY", "identifierSource": "HTTP_ROUTE"}
            ],
            "communications": [
                {
                    "transactionCodes": ["QUERY"],
                    "entryType": "HTTP",
                    "routingStrategy": "TRANSACTION_CODE",
                    "http": {},
                }
            ],
        }

        issues = []
        _check_http_route_identifiers(issues, ir)
        codes = {item["code"] for item in issues}

        self.assertIn("HTTP_ROUTE_ENDPOINT_MISSING", codes)
        self.assertIn("HTTP_ROUTE_ROUTING_INVALID", codes)
        self.assertNotIn("HTTP_ROUTE_COMMUNICATION_MISSING", codes)

    def test_same_endpoint_conflict(self):
        ir = {
            "transactions": [
                {"transactionCode": "A", "identifierSource": "HTTP_ROUTE"},
                {"transactionCode": "B", "identifierSource": "HTTP_ROUTE"},
            ],
            "communications": [
                {
                    "transactionCodes": ["A"],
                    "routingStrategy": "METHOD_LEVEL",
                    "http": {"endpointPath": "/x/query", "method": "POST"},
                },
                {
                    "transactionCodes": ["B"],
                    "routingStrategy": "METHOD_LEVEL",
                    "http": {"endpointPath": "/x/query", "method": "POST"},
                },
            ],
        }

        issues = []
        _check_http_route_identifiers(issues, ir)

        self.assertEqual(
            {"HTTP_ROUTE_ENDPOINT_CONFLICT"}, {item["code"] for item in issues}
        )

    def test_transaction_code_identifier_is_ignored(self):
        ir = {
            "transactions": [
                {"transactionCode": "ZJSZ001", "identifierSource": "TRANSACTION_CODE"}
            ],
            "communications": [],
        }

        issues = []
        _check_http_route_identifiers(issues, ir)

        self.assertEqual([], issues)


if __name__ == "__main__":
    unittest.main()