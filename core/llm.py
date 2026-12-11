"""OpenAI-compatible chat-completions client used by all core features."""

from __future__ import annotations

import logging
import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI, OpenAIError

from .config import PROJECT_ENV_FILE, load_project_env
from .dataio import DataFormatError, parse_json_document
from .logging_setup import format_payload, redact_for_log

LOGGER = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_TIMEOUT = 120.0
# 网络重试交给调用方（提取层）统一决策，避免 SDK 内部重试把单次调用放大成 3×timeout
DEFAULT_MAX_RETRIES = 0
MAX_RETRIES_LIMIT = 5
REQUEST_TEMPERATURE = 0
# 单次补全的输出上限：默认给足结构化抽取所需空间，同时防止畸形配置请求无限输出
DEFAULT_MAX_TOKENS = 8192
MAX_TOKENS_LIMIT = 16384
# 全局 JSON 模式：要求模型直接返回 JSON 对象；个别兼容端点不支持时自动降级一次
DEFAULT_JSON_MODE = True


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
    max_retries: int = DEFAULT_MAX_RETRIES
    max_tokens: int = DEFAULT_MAX_TOKENS
    json_mode: bool = DEFAULT_JSON_MODE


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


def _max_retries(value: str | int | None) -> int:
    raw_value: str | int = DEFAULT_MAX_RETRIES if value is None else value
    try:
        retries = int(raw_value)
    except (TypeError, ValueError) as error:
        raise LLMConfigurationError(
            f"LLM_MAX_RETRIES 必须是 0~{MAX_RETRIES_LIMIT} 的整数，"
            f"当前值为 {raw_value!r}"
        ) from error
    if retries < 0 or retries > MAX_RETRIES_LIMIT:
        raise LLMConfigurationError(
            f"LLM_MAX_RETRIES 必须在 0~{MAX_RETRIES_LIMIT} 之间，"
            f"当前值为 {raw_value!r}"
        )
    return retries


def _max_tokens(value: str | int | None) -> int:
    raw_value: str | int = (
        DEFAULT_MAX_TOKENS if value is None else value
    )
    try:
        tokens = int(raw_value)
    except (TypeError, ValueError) as error:
        raise LLMConfigurationError(
            f"LLM_MAX_TOKENS 必须是 1~{MAX_TOKENS_LIMIT} 的整数，"
            f"当前值为 {raw_value!r}"
        ) from error
    if tokens < 1 or tokens > MAX_TOKENS_LIMIT:
        raise LLMConfigurationError(
            f"LLM_MAX_TOKENS 必须在 1~{MAX_TOKENS_LIMIT} 之间，"
            f"当前值为 {raw_value!r}"
        )
    return tokens


def _json_mode(value: str | bool | None) -> bool:
    if value is None:
        return DEFAULT_JSON_MODE
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() not in {"0", "false", "off", "no", "disable"}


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
    max_retries: int | None = None,
    max_tokens: int | None = None,
    json_mode: bool | None = None,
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
    configured_retries: str | int | None = (
        max_retries
        if max_retries is not None
        else _non_empty(os.getenv("LLM_MAX_RETRIES"))
    )
    configured_tokens: str | int | None = (
        max_tokens
        if max_tokens is not None
        else _non_empty(os.getenv("LLM_MAX_TOKENS"))
    )
    configured_json_mode: str | bool | None = (
        json_mode
        if json_mode is not None
        else _non_empty(os.getenv("LLM_JSON_MODE"))
    )
    return LLMSettings(
        api_key=resolved_key,
        base_url=base_url,
        model=model,
        timeout=_timeout_seconds(configured_timeout),
        max_retries=_max_retries(configured_retries),
        max_tokens=_max_tokens(configured_tokens),
        json_mode=_json_mode(configured_json_mode),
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


def _log_llm_payloads(
    logger: logging.Logger,
    model: str,
    messages: list[dict[str, str]],
    *,
    max_chars: int,
) -> None:
    """Log the full request messages (redacted and size-bounded)."""
    payload = [
        {"role": message.get("role"), "content": message.get("content")}
        for message in messages
    ]
    logger.info(
        "LLM 请求消息 model=%s messages=%d payload=%s",
        model,
        len(messages),
        format_payload(payload, max_chars=max_chars),
    )


def _with_json_instruction(
    messages: list[dict[str, str]]
) -> list[dict[str, str]]:
    """json_object 端点要求消息正文出现 “json” 字样，缺失时补一条明确指令。"""
    text = " ".join(
        str(message.get("content", "")) for message in messages
    ).casefold()
    if "json" in text:
        return messages
    return [
        *messages,
        {
            "role": "user",
            "content": "只输出 JSON，不要输出 Markdown、代码块或额外解释。",
        },
    ]


def call_chat_completion(
    messages: list[dict[str, str]],
    *,
    api_key: str | None = None,
    timeout: float | None = None,
    max_tokens: int | None = None,
    json_mode: bool | None = None,
) -> LLMResponse:
    """Call an OpenAI-compatible Chat Completions endpoint."""
    from .logging_setup import LoggingOptions

    settings = get_llm_settings(
        api_key=api_key,
        timeout=timeout,
        max_tokens=max_tokens,
        json_mode=json_mode,
    )
    options = LoggingOptions.from_environment()
    debug_enabled = LOGGER.isEnabledFor(logging.DEBUG)
    log_messages = options.llm_messages or debug_enabled
    log_responses = options.llm_responses or debug_enabled
    request_chars = sum(len(str(message.get("content", ""))) for message in messages)
    LOGGER.info(
        "LLM 请求开始 model=%s baseUrl=%s messages=%d chars=%d timeout=%.1fs maxRetries=%d maxTokens=%d jsonMode=%s",
        settings.model,
        settings.base_url,
        len(messages),
        request_chars,
        settings.timeout,
        settings.max_retries,
        settings.max_tokens,
        settings.json_mode,
    )
    if log_messages:
        _log_llm_payloads(
            LOGGER,
            settings.model,
            messages,
            max_chars=options.payload_max_chars,
        )
    started = time.perf_counter()
    finish_reason: str | None = None
    try:
        client = OpenAI(
            api_key=settings.api_key,
            base_url=settings.base_url,
            timeout=settings.timeout,
            max_retries=settings.max_retries,
        )
        request_options: dict[str, Any] = {
            "model": settings.model,
            "messages": (
                _with_json_instruction(messages)
                if settings.json_mode
                else messages
            ),
            "temperature": REQUEST_TEMPERATURE,
            "max_tokens": settings.max_tokens,
        }
        if settings.json_mode:
            request_options["response_format"] = {"type": "json_object"}
        try:
            completion = client.chat.completions.create(**request_options)
        except OpenAIError as error:
            if not settings.json_mode or "response_format" not in str(error).lower():
                raise
            LOGGER.warning(
                "LLM 不支持 response_format=json_object，已降级为普通文本模式 model=%s error=%s",
                settings.model,
                redact_for_log(str(error))[:200],
            )
            request_options.pop("response_format", None)
            completion = client.chat.completions.create(**request_options)
        choice = completion.choices[0]
        content = choice.message.content
        finish_reason = getattr(choice, "finish_reason", None)
    except (
        OpenAIError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
    ) as error:
        LOGGER.error(
            "LLM 请求失败 model=%s durationMs=%.1f errorType=%s error=%s",
            settings.model,
            (time.perf_counter() - started) * 1000,
            type(error).__name__,
            redact_for_log(str(error)),
        )
        raise LLMRequestError(f"LLM 请求失败：{error}") from error

    duration_ms = (time.perf_counter() - started) * 1000
    usage = getattr(completion, "usage", None)
    LOGGER.info(
        "LLM 请求完成 model=%s durationMs=%.1f responseChars=%d promptTokens=%s completionTokens=%s",
        settings.model,
        duration_ms,
        len(content) if isinstance(content, str) else -1,
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
    )

    if not isinstance(content, str):
        LOGGER.error("LLM 返回内容不是文本 model=%s contentType=%s", settings.model, type(content).__name__)
        raise LLMRequestError("LLM 返回的 message.content 不是文本")
    if log_responses:
        LOGGER.info(
            "LLM 响应原文 model=%s durationMs=%.1f finishReason=%s rawChars=%d content=%s",
            settings.model,
            duration_ms,
            finish_reason or "-",
            len(content),
            format_payload(content, max_chars=options.payload_max_chars),
        )
    if not strip_think_blocks(content):
        LOGGER.error(
            "LLM 返回内容为空 model=%s durationMs=%.1f finishReason=%s maxTokens=%d rawChars=%d",
            settings.model,
            duration_ms,
            finish_reason or "-",
            settings.max_tokens,
            len(content),
        )
        raise LLMRequestError(
            f"LLM 返回内容为空（finish_reason={finish_reason or '-'}，"
            f"max_tokens={settings.max_tokens}）；请检查提示词与 LLM_MAX_TOKENS 后重试"
        )
    response = parse_llm_content(content)
    if response.parse_error and finish_reason == "length":
        LOGGER.error(
            "LLM 输出被截断 model=%s finishReason=length maxTokens=%d responseChars=%d",
            settings.model,
            settings.max_tokens,
            len(content),
        )
        raise LLMRequestError(
            f"LLM 输出被截断（finish_reason=length，max_tokens={settings.max_tokens}）；"
            "JSON 不完整，请提高 LLM_MAX_TOKENS 或缩小单次任务范围后重试"
        )
    if response.parse_error:
        LOGGER.warning(
            "LLM 响应 JSON 解析失败 model=%s durationMs=%.1f responseChars=%d error=%s",
            settings.model,
            duration_ms,
            len(content),
            response.parse_error,
        )
    else:
        LOGGER.debug(
            "LLM 响应内容 model=%s payload=%s",
            settings.model,
            format_payload(response.data),
        )
        if finish_reason == "length":
            LOGGER.warning(
                "LLM 输出达到 max_tokens 上限但 JSON 完整 model=%s maxTokens=%d",
                settings.model,
                settings.max_tokens,
            )
    return response
