"""Meaning-to-English constant naming for IR code enums."""

from __future__ import annotations

import re

MEANING_ENGLISH_NAMES = {
    "调用成功": "SUCCESS",
    "查询成功": "SUCCESS",
    "成功": "SUCCESS",
    "查询失败": "FAILED",
    "失败": "FAILED",
    "用户信息校验异常": "USER_INFO_VALIDATION_ERROR",
    "银行端访问IP地址异常": "BANK_IP_ACCESS_ERROR",
    "验证TOKEN时访问权限服务器异常": "TOKEN_AUTH_SERVER_ERROR",
    "无权限访问请申请权限": "ACCESS_DENIED",
    "TOKEN已过期请重新获取": "TOKEN_EXPIRED",
    "TOKEN格式不合法请输入正确格式或重新获取": "INVALID_TOKEN_FORMAT",
    "住委资源服务器访问异常": "HOUSING_RESOURCE_SERVER_ERROR",
}

_KEYWORD_RULES = (
    (("TOKEN", "格式不合法"), "INVALID_TOKEN_FORMAT"),
    (("TOKEN", "过期"), "TOKEN_EXPIRED"),
    (("无权限",), "ACCESS_DENIED"),
    (("银行端", "IP"), "BANK_IP_ACCESS_ERROR"),
    (("TOKEN", "服务器"), "TOKEN_AUTH_SERVER_ERROR"),
    (("住委",), "HOUSING_RESOURCE_SERVER_ERROR"),
    (("用户信息", "校验"), "USER_INFO_VALIDATION_ERROR"),
    (("成功",), "SUCCESS"),
    (("失败",), "FAILED"),
)

_STRIP_RE = re.compile(r"[\s，。；;：:、（）()【】\[\]！!？?]")
_ASCII_RE = re.compile(r"[A-Za-z0-9 _.-]+")
_NON_NAME_RE = re.compile(r"[^A-Za-z0-9]+")


def _compact(meaning: str) -> str:
    return _STRIP_RE.sub("", str(meaning or "").replace("\u3000", " ")).upper()


def meaning_slug(meaning: str) -> str | None:
    """Translate a Chinese code meaning to a semantic English slug."""
    original = str(meaning or "").strip()
    compact = _compact(original)
    if not compact:
        return None
    if compact in MEANING_ENGLISH_NAMES:
        return MEANING_ENGLISH_NAMES[compact]
    if _ASCII_RE.fullmatch(original):
        slug = _NON_NAME_RE.sub("_", original).strip("_").upper()
        if slug:
            return slug
    for keywords, slug in _KEYWORD_RULES:
        if all(keyword.upper() in compact for keyword in keywords):
            return slug
    return None


def _dedupe(base: str, used: set[str] | None) -> str:
    if used is None:
        return base
    name = base
    index = 2
    while name in used:
        name = f"{base}_{index}"
        index += 1
    used.add(name)
    return name


def code_constant(
    dimension: str,
    code: str,
    meaning: str,
    used: set[str] | None = None,
) -> str:
    """Build a semantic enum/constant name, falling back to CODE_<code>."""
    slug = meaning_slug(meaning)
    if slug:
        base = f"{dimension}_{slug}"
    else:
        base = f"{dimension}_CODE_{code}"
    base = _NON_NAME_RE.sub("_", base).strip("_").upper()
    if not base:
        base = "VALUE"
    if base[0].isdigit():
        base = "C_" + base
    return _dedupe(base, used)


def value_constant(
    meaning: str,
    code: str,
    used: set[str] | None = None,
) -> str:
    """Build an enum-value constant name inside a single dimension group."""
    slug = meaning_slug(meaning)
    base = slug if slug else f"CODE_{code}"
    base = _NON_NAME_RE.sub("_", base).strip("_").upper()
    if not base:
        base = "VALUE"
    if base[0].isdigit():
        base = "C_" + base
    return _dedupe(base, used)


def pascal_identifier(value: str) -> str:
    """Convert an IR identifier such as ``QUERY_STATUS`` to ``QueryStatus``."""
    tokens = [token for token in _NON_NAME_RE.split(str(value or "")) if token]
    name = "".join(token[:1].upper() + token[1:].lower() for token in tokens)
    if not name:
        name = "CodeSet"
    if name[0].isdigit():
        name = "Code" + name
    return name