"""Centralized backend logging configuration.

Call :func:`configure_logging` once at process start (``create_app`` does this),
then business modules only need ``logging.getLogger(__name__)``.

Everything is configured through environment variables so the same code can be
used by the FastAPI service, the Gradio debug UI and the CLI nodes:

``LOG_LEVEL``                 DEBUG / INFO / WARNING / ERROR (default INFO)
``LOG_FILE_ENABLED``          write a rotating file in addition to stderr
``LOG_DIR``                   log directory (default ``generated/logs``)
``LOG_FILE_NAME``             log file name (default ``agentbridge.log``)
``LOG_MAX_BYTES``             max size per file before rotation (default 10 MiB)
``LOG_BACKUP_COUNT``          rotated files kept on disk (default 5)
``LOG_HTTP_BODY``             log request/response JSON bodies (default true)
``LOG_HTTP_MAX_CAPTURE_BYTES`` max bytes captured per body (default 1 MiB)
``LOG_PAYLOAD_MAX_CHARS``     max characters of a body written per log record
``LOG_LLM_MESSAGES``          log LLM request messages at INFO (default true)
``LOG_LLM_RESPONSES``         log raw LLM responses at INFO (default true)
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
from contextvars import ContextVar
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT

DEFAULT_LOG_DIR = PROJECT_ROOT / "generated" / "logs"
DEFAULT_LOG_FILE_NAME = "agentbridge.log"
DEFAULT_LOG_FORMAT = (
    "%(asctime)s %(levelname)-8s [%(request_id)s] %(name)s:%(lineno)d - %(message)s"
)
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 5
DEFAULT_HTTP_MAX_CAPTURE_BYTES = 1024 * 1024
DEFAULT_PAYLOAD_MAX_CHARS = 4000
REDACTED = "***REDACTED***"

request_id_var: ContextVar[str] = ContextVar("agentbridge_request_id", default="-")

_SENSITIVE_KEY_RE = re.compile(
    r"(password|passwd|pwd|secret|token|api[-_]?key|apikey|authorization|cookie"
    r"|session[-_]?id|credential|private[-_]?key|access[-_]?key)",
    re.IGNORECASE,
)
# 不含凭据语义的键：即使命中上面的子串（如 validationPassed），也只递归处理值
_SAFE_KEY_RE = re.compile(
    r"^(passed|validation[-_]?passed|status|ok|result)$",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9]{6,}\b")
_ASSIGNMENT_RE = re.compile(
    r"((?<![A-Za-z0-9_])[\"']?(?:password|passwd|pwd|token|secret|api[_-]?key|apikey"
    r"|session[-_]?id|credential)[\"']?\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;&\"'}]+)",
    re.IGNORECASE,
)

_configured = False
_lock = threading.Lock()


@dataclass(frozen=True)
class LoggingOptions:
    """Resolved logging configuration (explicit values override the env)."""

    level: int = logging.INFO
    file_enabled: bool = True
    log_dir: Path = DEFAULT_LOG_DIR
    file_name: str = DEFAULT_LOG_FILE_NAME
    max_bytes: int = DEFAULT_MAX_BYTES
    backup_count: int = DEFAULT_BACKUP_COUNT
    http_body: bool = True
    http_max_capture_bytes: int = DEFAULT_HTTP_MAX_CAPTURE_BYTES
    payload_max_chars: int = DEFAULT_PAYLOAD_MAX_CHARS
    llm_messages: bool = True
    llm_responses: bool = True

    @property
    def log_file(self) -> Path:
        return self.log_dir / self.file_name

    @classmethod
    def from_environment(cls) -> LoggingOptions:
        return cls(
            level=parse_log_level(os.getenv("LOG_LEVEL")),
            file_enabled=_env_bool("LOG_FILE_ENABLED", True),
            log_dir=_env_path("LOG_DIR", DEFAULT_LOG_DIR),
            file_name=_non_empty(os.getenv("LOG_FILE_NAME")) or DEFAULT_LOG_FILE_NAME,
            max_bytes=_env_int("LOG_MAX_BYTES", DEFAULT_MAX_BYTES, minimum=1024),
            backup_count=_env_int("LOG_BACKUP_COUNT", DEFAULT_BACKUP_COUNT, minimum=0),
            http_body=_env_bool("LOG_HTTP_BODY", True),
            http_max_capture_bytes=_env_int(
                "LOG_HTTP_MAX_CAPTURE_BYTES",
                DEFAULT_HTTP_MAX_CAPTURE_BYTES,
                minimum=0,
            ),
            payload_max_chars=_env_int(
                "LOG_PAYLOAD_MAX_CHARS",
                DEFAULT_PAYLOAD_MAX_CHARS,
                minimum=200,
            ),
            llm_messages=_env_bool("LOG_LLM_MESSAGES", True),
            llm_responses=_env_bool("LOG_LLM_RESPONSES", True),
        )


class RequestIdFilter(logging.Filter):
    """Inject the current request id when a record does not carry one."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", ""):
            record.request_id = current_request_id()
        return True


def parse_log_level(value: str | int | None) -> int:
    if isinstance(value, int):
        return value
    text = str(value or "").strip().upper()
    mapping = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARN": logging.WARNING,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
        "FATAL": logging.CRITICAL,
    }
    return mapping.get(text, logging.INFO)


def current_request_id() -> str:
    return request_id_var.get() or "-"


def set_request_id(value: str | None) -> Any:
    """Bind ``value`` to the current context; return a token for resetting."""
    return request_id_var.set(value if value else "-")


def reset_request_id(token: Any) -> None:
    request_id_var.reset(token)


def _redact_assignment(match: re.Match[str]) -> str:
    raw = match.group(2)
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return f"{match.group(1)}{raw[0]}{REDACTED}{raw[0]}"
    return f"{match.group(1)}{REDACTED}"


def redact_text(text: str) -> str:
    """Mask credentials that appear as free text (headers, raw bodies)."""
    cleaned = _BEARER_RE.sub(r"\1" + REDACTED, text)
    cleaned = _SK_KEY_RE.sub(REDACTED, cleaned)
    return _ASSIGNMENT_RE.sub(_redact_assignment, cleaned)


def truncate_text(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}...(已截断，原始长度 {len(text)} 字符)"


def redact_for_log(
    value: Any,
    *,
    max_depth: int = 8,
    max_items: int = 100,
    max_string: int = 4000,
) -> Any:
    """Return a log-safe copy of ``value`` with secrets masked and size bounded."""
    if max_depth < 0:
        return "<MAX_DEPTH>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return truncate_text(redact_text(value), max_string)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= max_items:
                result["..."] = f"<截断，共 {len(value)} 项>"
                break
            text_key = str(key)
            if _SAFE_KEY_RE.match(text_key):
                result[text_key] = redact_for_log(
                    item,
                    max_depth=max_depth - 1,
                    max_items=max_items,
                    max_string=max_string,
                )
            elif _SENSITIVE_KEY_RE.search(text_key):
                result[text_key] = REDACTED
            else:
                result[text_key] = redact_for_log(
                    item,
                    max_depth=max_depth - 1,
                    max_items=max_items,
                    max_string=max_string,
                )
        return result
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        rendered = [
            redact_for_log(
                item,
                max_depth=max_depth - 1,
                max_items=max_items,
                max_string=max_string,
            )
            for item in items[:max_items]
        ]
        if len(items) > max_items:
            rendered.append(f"<截断，共 {len(items)} 项>")
        return rendered
    try:
        return truncate_text(redact_text(str(value)), max_string)
    except Exception:  # noqa: BLE001 - logging must never raise
        return "<UNSERIALIZABLE>"


def format_payload(payload: Any, *, max_chars: int = DEFAULT_PAYLOAD_MAX_CHARS) -> str:
    """Render a payload for one log record: redacted, JSON, size bounded."""
    import json

    try:
        text = json.dumps(
            redact_for_log(payload),
            ensure_ascii=False,
            default=str,
            sort_keys=False,
        )
    except (TypeError, ValueError):
        text = repr(payload)
    return truncate_text(text, max_chars)


def configure_logging(
    options: LoggingOptions | None = None,
    *,
    force: bool = False,
) -> LoggingOptions:
    """Install console + rotating-file handlers on the root logger.

    Idempotent unless ``force`` is set (handlers installed by this module are
    replaced, third-party handlers are left untouched).
    """
    with _lock:
        resolved = options or LoggingOptions.from_environment()
        global _configured
        root = logging.getLogger()
        if _configured and not force:
            return resolved

        if force:
            for handler in list(root.handlers):
                if getattr(handler, "_agentbridge_handler", False):
                    root.removeHandler(handler)
                    handler.close()

        root.setLevel(resolved.level)
        formatter = logging.Formatter(DEFAULT_LOG_FORMAT, DEFAULT_DATE_FORMAT)

        console = logging.StreamHandler(stream=sys.stderr)
        console.setFormatter(formatter)
        console.addFilter(RequestIdFilter())
        console._agentbridge_handler = True  # type: ignore[attr-defined]
        root.addHandler(console)

        if resolved.file_enabled:
            try:
                resolved.log_dir.mkdir(parents=True, exist_ok=True)
                file_handler = RotatingFileHandler(
                    resolved.log_file,
                    maxBytes=resolved.max_bytes,
                    backupCount=resolved.backup_count,
                    encoding="utf-8",
                )
                file_handler.setFormatter(formatter)
                file_handler.addFilter(RequestIdFilter())
                file_handler._agentbridge_handler = True  # type: ignore[attr-defined]
                root.addHandler(file_handler)
            except OSError as error:
                logging.getLogger(__name__).warning(
                    "无法创建日志文件 %s，仅输出到控制台：%s",
                    resolved.log_file,
                    error,
                )

        _configured = True
        logging.getLogger(__name__).info(
            "日志系统已初始化 level=%s file=%s httpBody=%s llmMessages=%s llmResponses=%s",
            logging.getLevelName(resolved.level),
            resolved.log_file if resolved.file_enabled else "<disabled>",
            resolved.http_body,
            resolved.llm_messages,
            resolved.llm_responses,
        )
        return resolved


def _non_empty(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _env_bool(name: str, default: bool) -> bool:
    text = _non_empty(os.getenv(name))
    if text is None:
        return default
    return text.lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int) -> int:
    text = _non_empty(os.getenv(name))
    if text is None:
        return default
    try:
        value = int(text)
    except ValueError:
        return default
    return max(minimum, value)


def _env_path(name: str, default: Path) -> Path:
    text = _non_empty(os.getenv(name))
    if text is None:
        return default
    path = Path(text).expanduser()
    return path if path.is_absolute() else (PROJECT_ROOT / path)