from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    import align
except ModuleNotFoundError:  # align.py 已从仓库移除，遗留用例改为跳过
    align = None
from core.config import load_project_env
from core.llm import LLMConfigurationError, call_chat_completion

ROOT = Path(__file__).resolve().parents[1]


class _FakeCompletions:
    def __init__(self, captured: dict) -> None:
        self.captured = captured

    def create(self, **kwargs):
        self.captured["request"] = kwargs
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))]
        )


class _FakeOpenAIClient:
    def __init__(self, captured: dict) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(captured))


def _fake_openai_factory(captured: dict):
    def create_client(**kwargs):
        captured["client"] = kwargs
        return _FakeOpenAIClient(captured)

    return create_client


class _FakeUrlOpenResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(
            {"choices": [{"message": {"content": "[]"}}]}
        ).encode("utf-8")


class ProjectConfigurationTests(unittest.TestCase):
    def test_root_env_exists_and_is_ignored(self) -> None:
        self.assertTrue((ROOT / ".env").is_file())
        ignored = {
            line.strip().lstrip("/")
            for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        }
        self.assertIn(".env", ignored)

    def test_dotenv_loads_key_without_overriding_explicit_environment(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dotenv-test-") as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text("DEEPSEEK_API_KEY=from-file\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertTrue(load_project_env(env_file))
                self.assertEqual("from-file", os.environ["DEEPSEEK_API_KEY"])
            with patch.dict(
                os.environ, {"DEEPSEEK_API_KEY": "explicit-value"}, clear=True
            ):
                load_project_env(env_file)
                self.assertEqual("explicit-value", os.environ["DEEPSEEK_API_KEY"])
            with patch.dict(
                os.environ, {"DEEPSEEK_API_KEY": ""}, clear=True
            ):
                load_project_env(env_file)
                self.assertEqual("from-file", os.environ["DEEPSEEK_API_KEY"])

    def test_shared_llm_client_loads_project_env_automatically(self) -> None:
        with tempfile.TemporaryDirectory(prefix="llm-dotenv-test-") as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text("LLM_API_KEY=loaded-on-call\n", encoding="utf-8")
            captured: dict = {}

            with (
                patch.dict(os.environ, {}, clear=True),
                patch("core.config.PROJECT_ENV_FILE", env_file),
                patch("core.llm.OpenAI", side_effect=_fake_openai_factory(captured)),
            ):
                call_chat_completion([{"role": "user", "content": "test"}])

            self.assertEqual("loaded-on-call", captured["client"]["api_key"])

    def test_llm_api_key_takes_precedence_over_legacy_key(self) -> None:
        captured: dict = {}
        environment = {
            "LLM_API_KEY": "preferred-key",
            "DEEPSEEK_API_KEY": "legacy-key",
        }
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fake_openai_factory(captured)),
        ):
            call_chat_completion([{"role": "user", "content": "test"}])

        self.assertEqual("preferred-key", captured["client"]["api_key"])

    def test_llm_client_falls_back_to_legacy_key(self) -> None:
        captured: dict = {}
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "legacy-key"}, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fake_openai_factory(captured)),
        ):
            call_chat_completion([{"role": "user", "content": "test"}])

        self.assertEqual("legacy-key", captured["client"]["api_key"])

    def test_llm_client_rejects_missing_api_keys_before_request(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI") as openai,
            self.assertRaisesRegex(
                LLMConfigurationError, "LLM_API_KEY 或 DEEPSEEK_API_KEY"
            ),
        ):
            call_chat_completion([{"role": "user", "content": "test"}])

        openai.assert_not_called()

    def test_llm_client_uses_documented_defaults(self) -> None:
        captured: dict = {}
        with (
            patch.dict(os.environ, {"LLM_API_KEY": "test-key"}, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fake_openai_factory(captured)),
        ):
            call_chat_completion([{"role": "user", "content": "test"}])

        self.assertEqual("https://api.deepseek.com", captured["client"]["base_url"])
        self.assertEqual(120.0, captured["client"]["timeout"])
        self.assertEqual(0, captured["client"]["max_retries"])
        self.assertEqual("deepseek-chat", captured["request"]["model"])
        self.assertEqual(0, captured["request"]["temperature"])

    def test_llm_client_uses_environment_overrides(self) -> None:
        captured: dict = {}
        environment = {
            "LLM_API_KEY": "test-key",
            "LLM_BASE_URL": "https://llm.internal.example/openai/v1",
            "LLM_MODEL": "internal-chat-model",
            "LLM_TIMEOUT": "45.5",
            "LLM_MAX_RETRIES": "2",
        }
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fake_openai_factory(captured)),
        ):
            call_chat_completion([{"role": "user", "content": "test"}])

        self.assertEqual(environment["LLM_BASE_URL"], captured["client"]["base_url"])
        self.assertEqual(45.5, captured["client"]["timeout"])
        self.assertEqual(2, captured["client"]["max_retries"])
        self.assertEqual(environment["LLM_MODEL"], captured["request"]["model"])

    def test_llm_client_rejects_invalid_timeout_before_request(self) -> None:
        for invalid in ("abc", "0", "-1", "nan", "inf"):
            with (
                self.subTest(timeout=invalid),
                patch.dict(
                    os.environ,
                    {"LLM_API_KEY": "test-key", "LLM_TIMEOUT": invalid},
                    clear=True,
                ),
                patch("core.llm.load_project_env"),
                patch("core.llm.OpenAI") as openai,
            ):
                with self.assertRaisesRegex(LLMConfigurationError, "LLM_TIMEOUT"):
                    call_chat_completion([{"role": "user", "content": "test"}])
                openai.assert_not_called()

    def test_llm_client_rejects_invalid_max_retries_before_request(self) -> None:
        for invalid in ("abc", "-1", "6"):
            with (
                self.subTest(max_retries=invalid),
                patch.dict(
                    os.environ,
                    {"LLM_API_KEY": "test-key", "LLM_MAX_RETRIES": invalid},
                    clear=True,
                ),
                patch("core.llm.load_project_env"),
                patch("core.llm.OpenAI") as openai,
            ):
                with self.assertRaisesRegex(
                    LLMConfigurationError, "LLM_MAX_RETRIES"
                ):
                    call_chat_completion([{"role": "user", "content": "test"}])
                openai.assert_not_called()

    @unittest.skipUnless(align is not None, "align 模块已从仓库移除")
    def test_legacy_align_entry_loads_project_env_automatically(self) -> None:
        with tempfile.TemporaryDirectory(prefix="align-dotenv-test-") as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text("DEEPSEEK_API_KEY=legacy-entry-key\n", encoding="utf-8")
            captured: dict = {}

            def fake_call(_messages):
                captured["called"] = True
                return type("Response", (), {"raw_content": "[]"})()

            with patch.dict(os.environ, {}, clear=True), patch(
                "core.config.PROJECT_ENV_FILE", env_file
            ), patch("align.call_chat_completion", side_effect=fake_call):
                self.assertEqual("[]", align.call_llm("test"))

            self.assertTrue(captured["called"])


if __name__ == "__main__":
    unittest.main()
