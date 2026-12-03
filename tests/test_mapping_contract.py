from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.mapping import MAPPING_PROMPT_VERSION, align_code_values

SOURCE = [{"code": "01", "name": "现金"}, {"code": "02", "name": "转账"}]
TARGET = [{"code": "1", "name": "现金支付"}, {"code": "2", "name": "银行转账"}]
ALIGNED = [
    {
        "src_code": "01",
        "src_name": "现金",
        "matched_code": "1",
        "confidence": 0.9,
        "reason": "同义",
    },
    {
        "src_code": "02",
        "src_name": "转账",
        "matched_code": "2",
        "confidence": 0.8,
        "reason": "同义",
    },
]


class MappingContractTests(unittest.TestCase):
    def _run(self, payload):
        captured: dict = {}

        def fake(messages):
            captured["messages"] = messages
            return payload

        with tempfile.TemporaryDirectory() as directory:
            artifact = align_code_values(
                SOURCE,
                TARGET,
                output_path=Path(directory) / "result.json",
                llm_callable=fake,
            )
        return artifact, captured

    def test_prompt_requires_results_object_and_records_version(self) -> None:
        artifact, captured = self._run({"results": ALIGNED})

        self.assertIn('"results"', captured["messages"][0]["content"])
        self.assertEqual(MAPPING_PROMPT_VERSION, artifact["prompt_version"])

    def test_results_object_is_parsed(self) -> None:
        artifact, _ = self._run({"results": ALIGNED})

        self.assertEqual("ok", artifact["status"])
        self.assertEqual(
            ["1", "2"], [item["matched_code"] for item in artifact["results"]]
        )

    def test_legacy_bare_array_is_still_supported(self) -> None:
        artifact, _ = self._run(ALIGNED)

        self.assertEqual("ok", artifact["status"])
        self.assertEqual(
            ["1", "2"], [item["matched_code"] for item in artifact["results"]]
        )

    def test_unexpected_top_level_shape_reports_both_formats(self) -> None:
        artifact, _ = self._run({"items": ALIGNED})

        self.assertEqual("parse_error", artifact["status"])
        self.assertIn("results", artifact["parse_error"])


if __name__ == "__main__":
    unittest.main()
