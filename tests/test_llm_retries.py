from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.llm import (
    LLMConfigurationError,
    LLMRequestError,
    call_chat_completion,
)
from openai import OpenAIError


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


class _FixedCompletions:
    def __init__(self, content: str, finish_reason: str | None) -> None:
        self.created: list[dict] = []
        self._content = content
        self._finish_reason = finish_reason

    def create(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=self._content),
                    finish_reason=self._finish_reason,
                )
            ]
        )


class _FixedClient:
    def __init__(self, completions: _FixedCompletions) -> None:
        self.chat = SimpleNamespace(completions=completions)


def _fixed_factory(completions: _FixedCompletions):
    def create(**_kwargs):
        return _FixedClient(completions)

    return create


class LLMOutputGuardTests(unittest.TestCase):
    def _run(
        self,
        content: str,
        finish_reason: str | None = None,
        env: dict[str, str] | None = None,
    ):
        completions = _FixedCompletions(content, finish_reason)
        environment = {"LLM_API_KEY": "test-key", **(env or {})}
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fixed_factory(completions)),
        ):
            response = call_chat_completion([{"role": "user", "content": "hi"}])
        return response, completions

    def test_default_max_tokens_is_sent(self) -> None:
        _, completions = self._run("{}")

        self.assertEqual(8192, completions.created[0]["max_tokens"])

    def test_environment_can_lower_max_tokens(self) -> None:
        _, completions = self._run("{}", env={"LLM_MAX_TOKENS": "2048"})

        self.assertEqual(2048, completions.created[0]["max_tokens"])

    def test_invalid_max_tokens_is_rejected_before_request(self) -> None:
        for invalid in ("abc", "0", "-1", "16385"):
            with (
                self.subTest(value=invalid),
                patch.dict(
                    os.environ,
                    {"LLM_API_KEY": "test-key", "LLM_MAX_TOKENS": invalid},
                    clear=True,
                ),
                patch("core.llm.load_project_env"),
                patch("core.llm.OpenAI") as client,
            ):
                with self.assertRaisesRegex(LLMConfigurationError, "LLM_MAX_TOKENS"):
                    call_chat_completion([{"role": "user", "content": "hi"}])
                client.assert_not_called()

    def test_empty_content_raises_explicit_error(self) -> None:
        with self.assertRaisesRegex(LLMRequestError, "内容为空"):
            self._run("   \n")

    def test_reasoning_only_content_raises_explicit_error(self) -> None:
        with self.assertRaisesRegex(LLMRequestError, "内容为空"):
            self._run("<think>先想一想</think>")

    def test_truncated_output_raises_explicit_error(self) -> None:
        with self.assertRaisesRegex(LLMRequestError, "截断"):
            self._run('{"transactions": [', finish_reason="length")

    def test_complete_json_at_token_limit_still_succeeds(self) -> None:
        response, _ = self._run('{"transactions": []}', finish_reason="length")

        self.assertEqual({"transactions": []}, response.data)

    def test_default_request_asks_for_json_object(self) -> None:
        _, completions = self._run("{}")

        self.assertEqual(
            {"type": "json_object"}, completions.created[0]["response_format"]
        )

    def test_json_mode_can_be_disabled_by_environment(self) -> None:
        _, completions = self._run("{}", env={"LLM_JSON_MODE": "off"})

        self.assertNotIn("response_format", completions.created[0])

    def test_missing_json_keyword_gets_an_extra_instruction(self) -> None:
        completions = _FixedCompletions("{}", None)
        with (
            patch.dict(
                os.environ, {"LLM_API_KEY": "test-key"}, clear=True
            ),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fixed_factory(completions)),
        ):
            call_chat_completion([{"role": "user", "content": "回答问题"}])

        sent = completions.created[0]["messages"]
        self.assertIn("JSON", sent[-1]["content"])

    def test_unsupported_response_format_falls_back_once(self) -> None:
        class _FlakyCompletions:
            def __init__(self) -> None:
                self.created: list[dict] = []

            def create(self, **kwargs):
                self.created.append(kwargs)
                if len(self.created) == 1:
                    raise OpenAIError("response_format is not supported")
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(content="{}"),
                            finish_reason=None,
                        )
                    ]
                )

        completions = _FlakyCompletions()
        with (
            patch.dict(
                os.environ,
                {"LLM_API_KEY": "test-key", "LLM_JSON_MODE": "on"},
                clear=True,
            ),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_fixed_factory(completions)),
        ):
            response = call_chat_completion(
                [{"role": "user", "content": "return json"}]
            )

        self.assertEqual({}, response.data)
        self.assertEqual(2, len(completions.created))
        self.assertIn("response_format", completions.created[0])
        self.assertNotIn("response_format", completions.created[1])


if __name__ == "__main__":
    unittest.main()