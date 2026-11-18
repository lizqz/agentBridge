from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.llm import LLMConfigurationError, call_chat_completion


class _Completions:
    def create(self, **_kwargs):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))]
        )


class _Client:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_Completions())


def _factory(captured: dict):
    def create(**kwargs):
        captured["client"] = kwargs
        return _Client()

    return create


class LLMRetrySettingsTests(unittest.TestCase):
    def test_defaults_to_no_sdk_retry(self) -> None:
        captured: dict = {}
        with (
            patch.dict(os.environ, {"LLM_API_KEY": "test-key"}, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_factory(captured)),
        ):
            call_chat_completion([{"role": "user", "content": "hi"}])

        self.assertEqual(0, captured["client"]["max_retries"])
        self.assertEqual(120.0, captured["client"]["timeout"])

    def test_environment_can_raise_retry_budget(self) -> None:
        captured: dict = {}
        with (
            patch.dict(
                os.environ,
                {"LLM_API_KEY": "test-key", "LLM_MAX_RETRIES": "2"},
                clear=True,
            ),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_factory(captured)),
        ):
            call_chat_completion([{"role": "user", "content": "hi"}])

        self.assertEqual(2, captured["client"]["max_retries"])

    def test_invalid_retry_budget_is_rejected_before_request(self) -> None:
        for invalid in ("abc", "-1", "6"):
            with (
                self.subTest(value=invalid),
                patch.dict(
                    os.environ,
                    {"LLM_API_KEY": "test-key", "LLM_MAX_RETRIES": invalid},
                    clear=True,
                ),
                patch("core.llm.load_project_env"),
                patch("core.llm.OpenAI") as client,
            ):
                with self.assertRaisesRegex(
                    LLMConfigurationError, "LLM_MAX_RETRIES"
                ):
                    call_chat_completion([{"role": "user", "content": "hi"}])
                client.assert_not_called()


if __name__ == "__main__":
    unittest.main()