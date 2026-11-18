"""ASGI middleware that records HTTP request/response details.

Request bodies are only captured for JSON payloads and are replayed downstream
unchanged. Multipart uploads are never buffered here (``_save_upload`` logs the
file name and size); response bodies are captured only for JSON responses.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any
from uuid import uuid4

from core.logging_setup import (
    LoggingOptions,
    format_payload,
    redact_text,
    reset_request_id,
    set_request_id,
    truncate_text,
)

LOGGER = logging.getLogger("agentbridge.http")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")
_JSON_CONTENT_TYPE = "application/json"
_MULTIPART_CONTENT_TYPE = "multipart/form-data"


class RequestLoggingMiddleware:
    """Pure ASGI middleware so streaming responses keep working."""

    def __init__(
        self,
        app: Any,
        *,
        options: LoggingOptions | None = None,
    ) -> None:
        self.app = app
        self.options = options or LoggingOptions.from_environment()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", "/"))
        query = scope.get("query_string", b"").decode("latin-1")
        client = scope.get("client")
        client_host = client[0] if client else "-"
        headers = _header_map(scope)
        content_type = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        content_length = _parse_int(headers.get("content-length"))
        request_id = self._resolve_request_id(headers.get("x-request-id"))
        token = set_request_id(request_id)
        started = time.perf_counter()
        is_api = path.startswith("/api")

        request_body_text: str | None = None
        body_receive = receive
        if self.options.http_body:
            if (
                content_type == _JSON_CONTENT_TYPE
                and content_length is not None
                and content_length > self.options.http_max_capture_bytes
            ):
                request_body_text = f"<请求体 {content_length} 字节，超过日志捕获上限，未记录>"
            elif content_type == _JSON_CONTENT_TYPE:
                request_body_text, body_receive = await self._capture_request_body(receive)
            elif content_type.startswith(_MULTIPART_CONTENT_TYPE):
                request_body_text = (
                    f"<multipart/form-data 文件上传，{content_length or '未知'} 字节，"
                    "内容未记录，文件名与大小见上传日志>"
                )

        LOGGER.log(
            logging.INFO if is_api else logging.DEBUG,
            "HTTP 请求开始 method=%s path=%s query=%s client=%s contentType=%s contentLength=%s requestBody=%s",
            method,
            path,
            query,
            client_host,
            content_type or "-",
            content_length if content_length is not None else "-",
            request_body_text if request_body_text is not None else "-",
        )

        status_code = 0
        response_headers: dict[str, str] = {}
        captured_body = bytearray()
        body_truncated = False

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code, response_headers, body_truncated
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 0))
                response_headers = _header_map_from_raw(message.get("headers", []))
                raw_headers = list(message.get("headers", []))
                if not any(key.lower() == b"x-request-id" for key, _ in raw_headers):
                    raw_headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": raw_headers}
            elif message["type"] == "http.response.body" and self.options.http_body:
                if _is_json(response_headers.get("content-type", "")):
                    chunk = message.get("body", b"")
                    if chunk and not body_truncated:
                        remaining = self.options.http_max_capture_bytes - len(captured_body)
                        if remaining > 0:
                            captured_body.extend(chunk[:remaining])
                            if len(chunk) > remaining:
                                body_truncated = True
                        else:
                            body_truncated = True
            await send(message)

        try:
            await self.app(scope, body_receive, send_wrapper)
        except Exception:
            LOGGER.exception(
                "HTTP 请求处理异常 method=%s path=%s client=%s durationMs=%.1f",
                method,
                path,
                client_host,
                (time.perf_counter() - started) * 1000,
            )
            raise
        else:
            duration_ms = (time.perf_counter() - started) * 1000
            response_body_text = self._render_response_body(captured_body, body_truncated)
            level = logging.INFO
            if status_code >= 500:
                level = logging.ERROR
            elif status_code >= 400:
                level = logging.WARNING
            if not is_api:
                level = logging.DEBUG
            LOGGER.log(
                level,
                "HTTP 响应 method=%s path=%s status=%s durationMs=%.1f responseBytes=%s responseBody=%s",
                method,
                path,
                status_code or "-",
                duration_ms,
                len(captured_body) if captured_body else "-",
                response_body_text,
            )
        finally:
            reset_request_id(token)

    async def _capture_request_body(self, receive: Any) -> tuple[str | None, Any]:
        """Read a JSON body and return a replay callable for downstream."""
        messages: list[dict[str, Any]] = []
        total = 0
        over_limit = False
        disconnected = False
        while True:
            message = await receive()
            if message.get("type") != "http.request":
                disconnected = message.get("type") == "http.disconnect"
                messages.append(message)
                break
            messages.append(message)
            total += len(message.get("body", b""))
            if total > self.options.http_max_capture_bytes:
                over_limit = True
                break
            if not message.get("more_body", False):
                break

        captured: str | None = None
        if not over_limit and not disconnected:
            raw = b"".join(message.get("body", b"") for message in messages)
            captured = self._render_request_body(raw)

        async def replay() -> dict[str, Any]:
            if messages:
                return messages.pop(0)
            return await receive()

        if over_limit:
            captured = "<请求体超过日志捕获上限，未记录内容>"
        return captured, replay

    def _render_request_body(self, raw: bytes) -> str | None:
        text = _decode_body(raw)
        if not text:
            return None
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            return truncate_text(redact_text(text), self.options.payload_max_chars)
        return format_payload(payload, max_chars=self.options.payload_max_chars)

    def _render_response_body(self, captured: bytearray, truncated: bool) -> str:
        if not captured:
            return "<响应体过大或未捕获>"
        text = _decode_body(bytes(captured))
        if truncated:
            text = f"{text}...(响应体已截断)"
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            return truncate_text(redact_text(text), self.options.payload_max_chars)
        return format_payload(payload, max_chars=self.options.payload_max_chars)

    def _resolve_request_id(self, candidate: str | None) -> str:
        if candidate and _REQUEST_ID_RE.match(candidate):
            return candidate
        return uuid4().hex[:16]


def install_request_logging(
    app: Any,
    *,
    options: LoggingOptions | None = None,
) -> None:
    """Attach :class:`RequestLoggingMiddleware` as the outermost middleware."""
    app.add_middleware(
        RequestLoggingMiddleware,
        options=options or LoggingOptions.from_environment(),
    )


def _header_map(scope: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in scope.get("headers", []):
        result[key.decode("latin-1").lower()] = value.decode("latin-1")
    return result


def _header_map_from_raw(raw_headers: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in raw_headers:
        result[key.decode("latin-1").lower()] = value.decode("latin-1")
    return result


def _is_json(content_type: str) -> bool:
    return content_type.split(";", 1)[0].strip().lower() == _JSON_CONTENT_TYPE


def _decode_body(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace")


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed >= 0 else None