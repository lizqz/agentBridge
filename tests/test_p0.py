from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core  # noqa: E402
from core.llm import call_chat_completion  # noqa: E402


class FakeCompletions:
    def __init__(self, captured):
        self.captured = captured

    def create(self, **kwargs):
        self.captured["request"] = kwargs
        content = '<think>内部推理</think>\n```json\n[{"ok": true}]\n```'
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


class P0Tests(unittest.TestCase):
    def test_real_data_files_are_loaded_even_when_wrapped_as_rtf(self):
        expected_counts = {
            "request_zjlx.json": 15,
            "sx_zjlx.json": 18,
            "cif_zjlx.json": 13,
            "answer_sxzjlx.json": 18,
            "answer_cifzjlx.json": 16,
        }
        for name, count in expected_counts.items():
            with self.subTest(name=name):
                loaded = core.load_json_data(ROOT / name)
                self.assertIsInstance(loaded, list)
                self.assertEqual(count, len(loaded))

    def test_llm_client_uses_required_endpoint_model_and_temperature(self):
        captured = {}

        def fake_openai(**kwargs):
            captured["client"] = kwargs
            return SimpleNamespace(
                chat=SimpleNamespace(completions=FakeCompletions(captured))
            )

        with (
            patch.dict(os.environ, {}, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=fake_openai),
        ):
            response = call_chat_completion(
                [{"role": "user", "content": "test"}],
                api_key="test-key",
            )
        self.assertEqual("https://api.deepseek.com", captured["client"]["base_url"])
        self.assertEqual("deepseek-chat", captured["request"]["model"])
        self.assertEqual(0, captured["request"]["temperature"])
        self.assertEqual([{"ok": True}], response.data)
        self.assertNotIn("<think>", response.content)

    def test_parse_failure_retains_raw_output_and_writes_artifact(self):
        raw = "<think>推理</think>这不是 JSON"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ai_result.json"
            artifact = core.align_code_values(
                ROOT / "request_zjlx.json",
                ROOT / "sx_zjlx.json",
                output_path=output,
                llm_callable=lambda messages: raw,
            )
            self.assertEqual("parse_error", artifact["status"])
            self.assertEqual(raw, artifact["raw_response"])
            self.assertTrue(artifact["parse_error"])
            self.assertTrue(output.is_file())
            persisted = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(raw, persisted["raw_response"])

    def test_name_based_scoring_handles_duplicate_source_codes(self):
        answers = core.load_json_data(ROOT / "answer_sxzjlx.json")
        source = [
            {"code": item["reqcode"], "name": item["desc"]} for item in answers
        ]
        results = [
            {
                "src_code": item["code"],
                "src_name": item["name"],
                "matched_code": answer["sxcode"],
                "confidence": 0.9,
                "reason": "名称语义对应",
            }
            for item, answer in zip(source, answers)
        ]
        results[0]["matched_code"] = "wrong"
        results[1]["matched_code"] = None
        artifact = {"source_items": source, "results": results}

        score = core.evaluate_alignment(artifact, answers)
        self.assertEqual(18, score["total"])
        self.assertEqual(16, score["correct"])
        self.assertEqual(1, score["wrong"])
        self.assertEqual(1, score["missing"])
        self.assertEqual({"配错", "漏配"}, {item["type"] for item in score["details"]})

        repeated_99_names = {
            item["src_name"] for item in results if item["src_code"] == "99"
        }
        self.assertEqual(7, len(repeated_99_names))

    def test_cif_scoring_uses_only_same_name_source_answer_pairs(self):
        source = core.load_json_data(ROOT / "request_zjlx.json")
        answers = core.load_json_data(ROOT / "answer_cifzjlx.json")
        expected = {item["desc"]: item["cifcode"] for item in answers}
        results = [
            {
                "src_code": item["code"],
                "src_name": item["name"],
                "matched_code": expected.get(item["name"]),
                "confidence": 0.9,
                "reason": "名称语义对应" if item["name"] in expected else "无对应项",
            }
            for item in source
        ]
        for item in results:
            if item["src_name"] == "港澳居民来往内地通行证":
                item["matched_code"] = "9"
        score = core.evaluate_alignment(
            {"source_items": source, "results": results}, answers
        )
        scored_names = {item["name"] for item in source} & set(expected)
        self.assertEqual(len(scored_names), score["total"])
        self.assertEqual(len(scored_names), score["correct"])
        self.assertEqual(len(source) - len(scored_names), len(score["unscored"]))

    def test_mapping_normalizes_missing_model_rows(self):
        model_output = [
            {
                "src_code": "01",
                "src_name": "身份证",
                "matched_code": "11",
                "confidence": 0.97,
                "reason": "身份证与居民身份证语义相同",
            }
        ]
        artifact = core.align_code_values(
            ROOT / "request_zjlx.json",
            ROOT / "sx_zjlx.json",
            output_path=None,
            llm_callable=lambda messages: model_output,
        )
        self.assertEqual("ok", artifact["status"])
        source_count = len(core.load_json_data(ROOT / "request_zjlx.json"))
        self.assertEqual(source_count, len(artifact["results"]))
        self.assertEqual("11", artifact["results"][0]["matched_code"])
        self.assertEqual("模型未返回该源项", artifact["results"][1]["reason"])
        self.assertTrue(artifact["warnings"])

        null_output = [
            {
                "src_code": item["code"],
                "src_name": item["name"],
                "matched_code": None,
                "confidence": 0,
                "reason": "候选中没有合理项",
            }
            for item in core.load_json_data(ROOT / "request_zjlx.json")
        ]
        null_artifact = core.align_code_values(
            ROOT / "request_zjlx.json",
            ROOT / "sx_zjlx.json",
            output_path=None,
            llm_callable=lambda messages: null_output,
        )
        self.assertTrue(
            all(
                item["reason"].startswith("无对应：")
                for item in null_artifact["results"]
            )
        )

    def test_cif_target_is_private_subset_and_prompt_blocks_cross_subset_codes(self):
        target = core.load_json_data(ROOT / "cif_zjlx.json")
        target_by_code = {item["code"]: item["name"] for item in target}
        self.assertEqual("居民身份证", target_by_code["1"])
        self.assertEqual("边民出入境通行证", target_by_code["b"])
        self.assertEqual("其他个人证件", target_by_code["c"])
        self.assertEqual("组织机构代码", target_by_code["z"])

        captured = {}

        def fake_llm(messages):
            captured["messages"] = messages
            return []

        core.align_code_values(
            ROOT / "request_zjlx.json",
            target,
            output_path=None,
            llm_callable=fake_llm,
        )
        system_prompt = captured["messages"][0]["content"]
        self.assertIn("业务子集+码", system_prompt)
        self.assertIn("不得混入其他子集", system_prompt)
        self.assertIn("无对应", system_prompt)

    def test_core_does_not_import_gradio(self):
        process = subprocess.run(
            [
                sys.executable,
                "-c",
                "import core, sys; print('gradio' in sys.modules)",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual("False", process.stdout.strip())
        for path in (ROOT / "core").glob("*.py"):
            self.assertNotIn("import gradio", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
