"""OpenAI-compatible chat-completions client used by all core features."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI, OpenAIError

from .config import PROJECT_ENV_FILE, load_project_env
from .dataio import DataFormatError, parse_json_document

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_TIMEOUT = 120.0
REQUEST_TEMPERATURE = 0


class LLMConfigurationError(RuntimeError):
    """Raised when the shared LLM client configuration is invalid."""


class LLMRequestError(RuntimeError):
    """Raised when the remote completion request fails."""


@dataclass(frozen=True)
class LLMSettings:
    api_key: str = field(repr=False)
    base_url: str
    model: str
    timeout: float


@dataclass(frozen=True)
class LLMResponse:
    raw_content: str
    content: str
    data: Any = None
    parse_error: str | None = None


def _non_empty(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _timeout_seconds(value: str | float | None) -> float:
    raw_value: str | float = DEFAULT_TIMEOUT if value is None else value
    try:
        timeout = float(raw_value)
    except (TypeError, ValueError) as error:
        raise LLMConfigurationError(
            f"LLM_TIMEOUT 必须是大于 0 的秒数，当前值为 {raw_value!r}"
        ) from error
    if not math.isfinite(timeout) or timeout <= 0:
        raise LLMConfigurationError(
            f"LLM_TIMEOUT 必须是大于 0 的有限秒数，当前值为 {raw_value!r}"
        )
    return timeout


def get_configured_model() -> str:
    """Return the effective model name without requiring an API key."""
    load_project_env()
    return _non_empty(os.getenv("LLM_MODEL")) or DEFAULT_MODEL


def __getattr__(name: str) -> Any:
    """Keep the former public names working while resolving them dynamically."""
    if name == "BASE_URL":
        load_project_env()
        return _non_empty(os.getenv("LLM_BASE_URL")) or DEFAULT_BASE_URL
    if name == "MODEL":
        return get_configured_model()
    raise AttributeError(name)


def get_llm_settings(
    *,
    api_key: str | None = None,
    timeout: float | None = None,
) -> LLMSettings:
    """Resolve and validate the shared OpenAI-compatible client settings."""
    load_project_env()
    resolved_key = (
        _non_empty(api_key)
        or _non_empty(os.getenv("LLM_API_KEY"))
        or _non_empty(os.getenv("DEEPSEEK_API_KEY"))
    )
    if not resolved_key:
        raise LLMConfigurationError(
            "未设置 LLM_API_KEY 或 DEEPSEEK_API_KEY；"
            f"请在项目根目录 {PROJECT_ENV_FILE.name} 中配置 LLM_API_KEY"
        )

    base_url = _non_empty(os.getenv("LLM_BASE_URL")) or DEFAULT_BASE_URL
    model = _non_empty(os.getenv("LLM_MODEL")) or DEFAULT_MODEL
    configured_timeout: str | float | None = (
        timeout if timeout is not None else _non_empty(os.getenv("LLM_TIMEOUT"))
    )
    return LLMSettings(
        api_key=resolved_key,
        base_url=base_url,
        model=model,
        timeout=_timeout_seconds(configured_timeout),
    )


def strip_think_blocks(content: str) -> str:
    """Remove reasoning blocks before presenting or parsing output."""
    cleaned = re.sub(
        r"<think\b[^>]*>.*?</think\s*>",
        "",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(
        r"<think\b[^>]*>.*\Z", "", cleaned, flags=re.IGNORECASE | re.DOTALL
    )
    return cleaned.strip()


def parse_llm_content(content: str) -> LLMResponse:
    """Strip reasoning and parse JSON while retaining the original response."""
    cleaned = strip_think_blocks(content)
    try:
        data = parse_json_document(cleaned)
        return LLMResponse(raw_content=content, content=cleaned, data=data)
    except DataFormatError as error:
        return LLMResponse(
            raw_content=content,
            content=cleaned,
            parse_error=str(error),
        )


def call_chat_completion(
    messages: list[dict[str, str]],
    *,
    api_key: str | None = None,
    timeout: float | None = None,
) -> LLMResponse:
    """Call an OpenAI-compatible Chat Completions endpoint."""
    settings = get_llm_settings(api_key=api_key, timeout=timeout)
    try:
        client = OpenAI(
            api_key=settings.api_key,
            base_url=settings.base_url,
            timeout=settings.timeout,
        )
        completion = client.chat.completions.create(
            model=settings.model,
            messages=messages,
            temperature=REQUEST_TEMPERATURE,
        )
        content = completion.choices[0].message.content
    except (
        OpenAIError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
    ) as error:
        raise LLMRequestError(f"LLM 请求失败：{error}") from error

    if not isinstance(content, str):
        raise LLMRequestError("LLM 返回的 message.content 不是文本")
    return parse_llm_content(content)
