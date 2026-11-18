from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.llm import call_chat_completion
from core.logging_setup import REDACTED


class _Completions:
    def __init__(self, content: str, finish_reason: str) -> None:
        self._content = content
        self._finish_reason = finish_reason

    def create(self, **_kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=self._content),
                    finish_reason=self._finish_reason,
                )
            ],
            usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7),
        )


class _Client:
    def __init__(self, content: str) -> None:
        self.chat = SimpleNamespace(completions=_Completions(content, "stop"))


def _factory(content: str):
    def create(**_kwargs):
        return _Client(content)

    return create


class LLMPayloadLoggingTests(unittest.TestCase):
    def _logs(
        self,
        content: str,
        messages: list[dict[str, str]],
        environment: dict[str, str] | None = None,
    ) -> str:
        env = {"LLM_API_KEY": "test-key", **(environment or {})}
        with (
            patch.dict(os.environ, env, clear=True),
            patch("core.llm.load_project_env"),
            patch("core.llm.OpenAI", side_effect=_factory(content)),
            self.assertLogs("core.llm", level="INFO") as captured,
        ):
            call_chat_completion(messages)
        return "\n".join(captured.output)

    def test_prompt_and_response_are_logged_by_default(self) -> None:
        logs = self._logs(
            '{"ok": true}',
            [{"role": "user", "content": "请提取 customerName 字段"}],
        )

        self.assertIn("LLM 请求消息", logs)
        self.assertIn("customerName", logs)
        self.assertIn("LLM 响应原文", logs)
        self.assertIn("finishReason=stop", logs)
        self.assertIn('\\"ok\\"', logs)

    def test_payloads_are_redacted(self) -> None:
        logs = self._logs(
            '{"password": "p@ssw0rd"}',
            [{"role": "user", "content": "password=p@ssw0rd"}],
        )

        self.assertNotIn("p@ssw0rd", logs)
        self.assertIn(REDACTED, logs)

    def test_switches_can_disable_payload_lines(self) -> None:
        logs = self._logs(
            '{"ok": true}',
            [{"role": "user", "content": "customerName"}],
            {"LOG_LLM_MESSAGES": "false", "LOG_LLM_RESPONSES": "false"},
        )

        self.assertNotIn("LLM 请求消息", logs)
        self.assertNotIn("LLM 响应原文", logs)


if __name__ == "__main__":
    unittest.main()