from __future__ import annotations

import unittest

from core.llm import LLMRequestError
from ir_pipeline.document import DocumentEvidence
from ir_pipeline.extractor import NarrowTaskRunner


def _evidence() -> DocumentEvidence:
    return DocumentEvidence(
        source_name="test.docx",
        source_path="test.docx",
        text="",
        paragraphs=[],
        fragments=[],
        tables=[],
        field_tables=[],
        code_tables=[],
        samples=[],
        redaction_count=0,
    )


class NarrowTaskRunnerRetryPolicyTests(unittest.TestCase):
    def test_provider_failure_stops_after_single_attempt(self) -> None:
        calls: list[list[dict[str, str]]] = []

        def failing(_messages):
            calls.append(_messages)
            raise LLMRequestError("LLM 请求失败：Request timed out.")

        evidence = _evidence()
        runner = NarrowTaskRunner(evidence, failing, max_attempts=3)
        result, errors = runner.run(
            "transactions",
            "transactions",
            evidence.topic_payload("transactions"),
            lambda value: value,
            "transactions",
            lambda value, item: [],
            evidence,
        )

        self.assertIsNone(result)
        self.assertEqual(1, len(calls))
        self.assertIn("Request timed out", errors[0])
        self.assertEqual(1, len(runner.traces))
        self.assertFalse(runner.traces[0].passed)

    def test_schema_failure_still_retries_full_budget(self) -> None:
        calls: list[list[dict[str, str]]] = []

        def empty_payload(_messages):
            calls.append(_messages)
            return "{}"

        evidence = _evidence()
        runner = NarrowTaskRunner(evidence, empty_payload, max_attempts=3)
        result, errors = runner.run(
            "transactions",
            "transactions",
            evidence.topic_payload("transactions"),
            lambda value: value,
            "transactions",
            lambda value, item: [],
            evidence,
        )

        self.assertIsNone(result)
        self.assertEqual(3, len(calls))
        self.assertEqual(3, len(runner.traces))
        self.assertTrue(
            any("顶层必须且只能包含 transactions" in error for error in errors)
        )


if __name__ == "__main__":
    unittest.main()