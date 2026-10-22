from __future__ import annotations

import json
import unittest
from typing import Any

from experiments.crypto_semantic_demo import (
    DEMO_CASES,
    NO_MATCH,
    DemoClassificationError,
    classify_semantically,
    legacy_keyword_classify,
    run_comparison,
)


class SequenceLLM:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = iter(responses)
        self.messages: list[list[dict[str, str]]] = []

    def __call__(self, messages: list[dict[str, str]]) -> Any:
        self.messages.append(messages)
        return next(self.responses)


def expected_response(case_id: str) -> dict[str, Any]:
    case = next(item for item in DEMO_CASES if item.case_id == case_id)
    if case_id == "CONTRADICTORY":
        quotes = [
            "业务报文使用固定SM4密钥并按ECB模式处理，整个运行期不得更换。",
            "每次交易必须重新生成SM4会话密钥，并使用SM2公钥封装，禁止复用。",
        ]
    else:
        quotes = [case.text]
    return {
        "classification": case.expected,
        "citations": [{"quote": quote} for quote in quotes],
    }


class CryptoSemanticDemoTests(unittest.TestCase):
    def test_legacy_rule_mirrors_literal_sm2_sm4_gate(self) -> None:
        self.assertEqual(
            "ENVELOPE_SM2_SM4",
            legacy_keyword_classify(next(item.text for item in DEMO_CASES if item.case_id == "E_STD")),
        )
        self.assertEqual(
            NO_MATCH,
            legacy_keyword_classify(next(item.text for item in DEMO_CASES if item.case_id == "E_SEM")),
        )

    def test_all_expected_semantic_results_pass_local_evidence_gate(self) -> None:
        for case in DEMO_CASES:
            with self.subTest(caseId=case.case_id):
                result = classify_semantically(
                    case.text,
                    case_id=case.case_id,
                    llm_callable=SequenceLLM([expected_response(case.case_id)]),
                    max_attempts=1,
                )
                self.assertEqual(case.expected, result.classification)
                self.assertTrue(result.citations)
                for citation in result.citations:
                    self.assertEqual(
                        citation.quote,
                        case.text[citation.start - 1 : citation.end],
                    )

    def test_fabricated_quote_is_rejected_then_exact_quote_is_accepted(self) -> None:
        case = next(item for item in DEMO_CASES if item.case_id == "NONE")
        fake = SequenceLLM(
            [
                {
                    "classification": "NONE",
                    "citations": [{"quote": "原文中根本不存在的引文"}],
                },
                expected_response(case.case_id),
            ]
        )

        result = classify_semantically(
            case.text, case_id=case.case_id, llm_callable=fake, max_attempts=2
        )

        self.assertEqual(2, result.attempts)
        self.assertIn(
            "QUOTE_NOT_EXACT_UNIQUE_SUBSTRING", result.rejected_attempt_errors[0]
        )
        retry_payload = json.loads(fake.messages[1][1]["content"])
        self.assertIn(
            "QUOTE_NOT_EXACT_UNIQUE_SUBSTRING",
            retry_payload["previousValidationErrors"],
        )

    def test_generic_public_key_text_cannot_be_promoted_to_sm2_sm4(self) -> None:
        case = next(item for item in DEMO_CASES if item.case_id == "GENERIC_ENVELOPE")
        fake = SequenceLLM(
            [
                {
                    "classification": "ENVELOPE_SM2_SM4",
                    "citations": [{"quote": case.text}],
                },
                expected_response(case.case_id),
            ]
        )

        result = classify_semantically(
            case.text, case_id=case.case_id, llm_callable=fake, max_attempts=2
        )

        self.assertEqual("INSUFFICIENT_EVIDENCE", result.classification)
        self.assertIn(
            "ENVELOPE_REQUIRES_EXPLICIT_SM2_FACT",
            result.rejected_attempt_errors[0],
        )
        self.assertIn(
            "ENVELOPE_REQUIRES_EXPLICIT_SM4_FACT",
            result.rejected_attempt_errors[0],
        )

    def test_invalid_label_and_extra_output_keys_are_never_accepted(self) -> None:
        case = next(item for item in DEMO_CASES if item.case_id == "PARTIAL_SM4")
        fake = SequenceLLM(
            [
                {
                    "classification": "UNKNOWN",
                    "citations": [{"quote": case.text}],
                    "reason": "extra key",
                }
            ]
        )

        with self.assertRaises(DemoClassificationError):
            classify_semantically(
                case.text, case_id=case.case_id, llm_callable=fake, max_attempts=1
            )

    def test_comparison_report_marks_old_wrong_new_correct_cases(self) -> None:
        responses = {case.case_id: expected_response(case.case_id) for case in DEMO_CASES}

        def fake(messages: list[dict[str, str]]) -> Any:
            payload = json.loads(messages[1]["content"])
            return responses[payload["caseId"]]

        report = run_comparison(llm_callable=fake, max_attempts=1)

        self.assertEqual(len(DEMO_CASES), report["summary"]["semanticCorrectCount"])
        self.assertEqual(len(DEMO_CASES), report["summary"]["semanticAcceptedCount"])
        self.assertGreater(report["summary"]["improvedCount"], 0)
        self.assertTrue(
            all(
                citation["quote"] in item["text"]
                for item in report["cases"]
                for citation in item["semantic"]["citations"]
            )
        )


if __name__ == "__main__":
    unittest.main()
