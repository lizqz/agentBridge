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

    def test_section_heading_uses_translated_title(self) -> None:
        transactions = [
            {
                "transactionCode": "SECTION_4_1",
                "transactionName": "查询提取人商业贷款信息",
                "entryType": "HTTP",
                "identifierSource": "SECTION_HEADING",
            }
        ]

        def fake_llm(_messages):
            return {
                "mappings": [
                    {
                        "name": "查询提取人商业贷款信息",
                        "javaName": "QueryCommercialLoanWithdrawalInfo",
                    }
                ]
            }

        names = _artifact_names(_partial(transactions, {}), llm_callable=fake_llm)

        self.assertEqual(
            "QueryCommercialLoanWithdrawalInfo", names[0]["classBaseName"]
        )
        self.assertEqual(
            "queryCommercialLoanWithdrawalInfo", names[0]["apiMethodName"]
        )
        self.assertEqual(
            "QueryCommercialLoanWithdrawalInfoRequest",
            names[0]["requestClassName"],
        )

    def test_section_heading_falls_back_to_code_when_llm_fails(self) -> None:
        transactions = [
            {
                "transactionCode": "SECTION_4_1",
                "transactionName": "查询提取人商业贷款信息",
                "entryType": "HTTP",
                "identifierSource": "SECTION_HEADING",
            }
        ]

        def broken_llm(_messages):
            raise RuntimeError("provider down")

        names = _artifact_names(_partial(transactions, {}), llm_callable=broken_llm)

        self.assertEqual("Section41", names[0]["classBaseName"])

    def test_ascii_section_title_translates_without_llm(self) -> None:
        transactions = [
            {
                "transactionCode": "SECTION_2_3",
                "transactionName": "Loan Query",
                "entryType": "HTTP",
                "identifierSource": "SECTION_HEADING",
            }
        ]

        names = _artifact_names(_partial(transactions, {}), llm_callable=None)

        self.assertEqual("LoanQuery", names[0]["classBaseName"])

    def test_transaction_code_naming_unchanged_with_llm_present(self) -> None:
        transactions = [
            {
                "transactionCode": "ZJSZ001",
                "transactionName": "查询",
                "entryType": "HTTP",
                "identifierSource": "TRANSACTION_CODE",
            }
        ]

        def must_not_call(_messages):
            raise AssertionError("TRANSACTION_CODE 不应调用模型翻译")

        names = _artifact_names(
            _partial(transactions, {}), llm_callable=must_not_call
        )

        self.assertEqual("Zjsz001", names[0]["classBaseName"])

    def test_section_naming_audit_records_source(self) -> None:
        transactions = [
            {
                "transactionCode": "SECTION_4_1",
                "transactionName": "查询提取人商业贷款信息",
                "entryType": "HTTP",
                "identifierSource": "SECTION_HEADING",
            }
        ]

        def fake_llm(_messages):
            return {
                "mappings": [
                    {
                        "name": "查询提取人商业贷款信息",
                        "javaName": "QueryCommercialLoanWithdrawalInfo",
                    }
                ]
            }

        audit: list[dict] = []
        _artifact_names(
            _partial(transactions, {}), llm_callable=fake_llm, name_audit=audit
        )

        self.assertEqual(1, len(audit))
        self.assertEqual("SECTION_4_1", audit[0]["transactionCode"])
        self.assertEqual("llm", audit[0]["nameSource"])
        self.assertEqual(
            "QueryCommercialLoanWithdrawalInfo", audit[0]["classBaseName"]
        )

    def test_section_translation_is_cached_across_calls(self) -> None:
        transactions = [
            {
                "transactionCode": "SECTION_9_9",
                "transactionName": "缓存专用唯一标题甲",
                "entryType": "HTTP",
                "identifierSource": "SECTION_HEADING",
            }
        ]
        calls: list[int] = []

        def counting_llm(_messages):
            calls.append(1)
            return {
                "mappings": [
                    {"name": "缓存专用唯一标题甲", "javaName": "CachedTitleA"}
                ]
            }

        cache: dict[str, str] = {}
        first = _artifact_names(
            _partial(transactions, {}),
            llm_callable=counting_llm,
            section_name_cache=cache,
        )
        second = _artifact_names(
            _partial(transactions, {}),
            llm_callable=counting_llm,
            section_name_cache=cache,
        )

        self.assertEqual(1, len(calls))
        self.assertEqual("CachedTitleA", first[0]["classBaseName"])
        self.assertEqual("CachedTitleA", second[0]["classBaseName"])


if __name__ == "__main__":
    unittest.main()