"""Structured-data input helpers shared by the reusable core library."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Union

InputData = Union[str, bytes, Path, list, dict]


class DataFormatError(ValueError):
    """Raised when an input cannot be decoded as a JSON document."""


def _read_input(value: InputData) -> Any:
    if isinstance(value, (list, dict)):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8-sig")
    if isinstance(value, Path):
        return value.read_text(encoding="utf-8-sig")
    if isinstance(value, str):
        try:
            path = Path(value)
            if path.is_file():
                return path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            pass
        return value
    raise TypeError("输入必须是路径、文本、bytes、list 或 dict")


def _decode_rtf_json(text: str) -> str:
    """Decode the JSON-bearing subset of RTF emitted by macOS TextEdit."""
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end < start:
        raise DataFormatError("RTF 中没有找到 JSON 数组")

    body = text[start : end + 1]
    body = re.sub(r"\\\r?\n", "\n", body)

    def unicode_char(match: re.Match[str]) -> str:
        value = int(match.group(1))
        if value < 0:
            value += 65536
        return chr(value)

    body = re.sub(r"\\u(-?\d+) ?", unicode_char, body)
    body = re.sub(r"\\'[0-9a-fA-F]{2}", "", body)
    body = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", body)
    body = re.sub(r"\\([{}\\])", r"\1", body)
    return body


def _remove_markdown_fence(text: str) -> str:
    stripped = text.strip()
    match = re.fullmatch(
        r"```(?:json)?\s*(.*?)\s*```", stripped, flags=re.IGNORECASE | re.DOTALL
    )
    return match.group(1) if match else stripped


def parse_json_document(text: str) -> Any:
    """Parse JSON from plain text, fenced output, or RTF-wrapped real data."""
    candidate = text.lstrip("\ufeff").strip()
    if candidate.startswith(r"{\rtf"):
        candidate = _decode_rtf_json(candidate)
    candidate = _remove_markdown_fence(candidate)

    try:
        return json.loads(candidate)
    except json.JSONDecodeError as first_error:
        decoder = json.JSONDecoder()
        positions = [
            position
            for position in (candidate.find("["), candidate.find("{"))
            if position >= 0
        ]
        for position in sorted(positions):
            try:
                value, _ = decoder.raw_decode(candidate[position:])
                return value
            except json.JSONDecodeError:
                continue
        raise DataFormatError(f"无法解析 JSON：{first_error.msg}") from first_error


def load_json_data(value: InputData) -> Any:
    """Load structured data without requiring callers to distinguish text and paths."""
    loaded = _read_input(value)
    if isinstance(loaded, (list, dict)):
        return loaded
    return parse_json_document(loaded)


def write_json(path: Union[str, Path], value: Any) -> Path:
    """Write UTF-8 JSON atomically enough for local interactive use."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(destination)
    return destination
