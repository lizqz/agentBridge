from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Callable, List, Optional, Sequence

from core.llm import LLMResponse, parse_llm_content

LOGGER = logging.getLogger(__name__)

LLMCallable = Callable[[list[dict[str, str]]], Any]
HeaderMapper = Callable[
    [Sequence[str], Sequence[Sequence[str]]], Optional[List[str]]
]

ROLE_TO_HEADER = {
    "name": "字段名称",
    "type": "数据类型",
    "required": "是否必须",
    "description": "中文描述",
    "note": "备注",
    "direction": "项目",
}
ROLE_NAMES = frozenset(ROLE_TO_HEADER)
SINGLE_ROLES = frozenset({"name", "type", "required", "direction"})
SKIP_MARKERS = ("修订", "版本号", "审核人", "批准人", "编制人")
MAX_SAMPLE_ROWS = 3
MAX_COLUMNS = 12

SYSTEM_PROMPT = (
    "你是接口文档表格表头识别器。"
    "你只判断每一列在接口字段表中承担的角色，不提取字段信息。"
    "只输出 JSON，不输出解释。"
)


def _coerce_response(value: Any) -> LLMResponse:
    if isinstance(value, LLMResponse):
        return value
    if isinstance(value, str):
        return parse_llm_content(value)
    if isinstance(value, (dict, list)):
        rendered = json.dumps(value, ensure_ascii=False)
        return LLMResponse(raw_content=rendered, content=rendered, data=value)
    raise TypeError("LLM 调用必须返回 LLMResponse、JSON 文本、dict 或 list")


def _sample_rows(
    rows: Sequence[Sequence[str]], column_count: int, limit: int = MAX_SAMPLE_ROWS
) -> List[List[str]]:
    samples: List[List[str]] = []
    for column in range(column_count):
        values: List[str] = []
        for row in rows:
            if column >= len(row):
                continue
            value = str(row[column]).strip()
            if value:
                values.append(value[:120])
            if len(values) >= limit:
                break
        samples.append(values)
    return samples


def _fingerprint(headers: Sequence[str], samples: Sequence[Sequence[str]]) -> str:
    payload = json.dumps(
        [[str(header).strip() for header in headers], list(samples)],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _messages(
    headers: Sequence[str],
    samples: Sequence[Sequence[str]],
    errors: Sequence[str],
) -> list[dict[str, str]]:
    payload = {
        "headers": [str(header).strip() for header in headers],
        "columnSamples": list(samples),
    }
    user = (
        "识别下列表格每一列的角色。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n\n角色只能是 name/type/required/description/note/direction/unknown。\n"
        "规则：name 是字段或参数名；type 是数据类型；required 是必填标识；"
        "direction 是输入/输出方向；description/note 是说明；无法判断用 unknown。\n"
        "必须且只能有一列 name，并且至少有 type 或 required 之一。\n"
        '输出 JSON：{"columns":[{"index":0,"role":"direction"}]}。只输出 JSON。'
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
    if errors:
        messages.append(
            {
                "role": "user",
                "content": "上次输出无效："
                + "; ".join(errors[-3:])
                + "。请重新输出合法 JSON。",
            }
        )
    return messages


def _parse_mapping(data: Any, column_count: int) -> List[Optional[str]]:
    if not isinstance(data, dict):
        raise ValueError("LLM 输出必须是 JSON 对象")
    columns = data.get("columns")
    if not isinstance(columns, list) or not columns:
        raise ValueError("LLM 输出缺少 columns 列表")
    roles: List[Optional[str]] = [None for _ in range(column_count)]
    single_seen: set[str] = set()
    for item in columns:
        if not isinstance(item, dict):
            raise ValueError("columns 项必须是对象")
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError) as error:
            raise ValueError("columns.index 必须是整数") from error
        role = str(item.get("role", "")).strip().lower()
        if index < 0 or index >= column_count:
            raise ValueError("columns.index 超出列范围")
        if role not in ROLE_NAMES:
            raise ValueError(f"未知列角色: {role}")
        if role in SINGLE_ROLES:
            if role in single_seen:
                raise ValueError(f"列角色重复: {role}")
            single_seen.add(role)
        if roles[index] is not None and roles[index] != role:
            raise ValueError("同一列出现多个角色")
        roles[index] = role
    known = {role for role in roles if role}
    if "name" not in known:
        raise ValueError("缺少 name 列")
    if not ({"type", "required"} & known):
        raise ValueError("缺少 type 或 required 列")
    return roles


def _render_headers(
    headers: Sequence[str], roles: Sequence[Optional[str]]
) -> List[str]:
    rendered: List[str] = []
    used: set[str] = set()
    for index, role in enumerate(roles):
        canonical = ROLE_TO_HEADER.get(role) if role else None
        if canonical and canonical not in used:
            rendered.append(canonical)
            used.add(canonical)
        else:
            rendered.append(str(headers[index]))
    return rendered


def normalize_table_headers(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    llm_callable: Optional[LLMCallable] = None,
    max_attempts: int = 2,
) -> Optional[List[str]]:
    if llm_callable is None:
        return None
    column_count = len(headers)
    if column_count < 2 or column_count > MAX_COLUMNS or len(rows) < 2:
        return None
    header_text = [str(header).strip() for header in headers]
    if any(marker in header for header in header_text for marker in SKIP_MARKERS):
        return None
    samples = _sample_rows(rows, column_count)
    if not any(samples):
        return None
    errors: List[str] = []
    attempts = max(1, int(max_attempts))
    for _attempt in range(attempts):
        try:
            response = _coerce_response(
                llm_callable(_messages(header_text, samples, errors))
            )
            roles = _parse_mapping(response.data, column_count)
            return _render_headers(header_text, roles)
        except Exception as error:
            errors.append(str(error))
    LOGGER.warning(
        "表头语义映射失败 headers=%s attempts=%d errors=%s",
        header_text,
        attempts,
        errors[-3:],
    )
    return None


def build_table_header_mapper(
    llm_callable: Optional[LLMCallable] = None,
    *,
    max_attempts: int = 2,
    max_tables: int = 8,
) -> Optional[HeaderMapper]:
    if llm_callable is None:
        return None
    cache: dict[str, Optional[List[str]]] = {}
    state = {"calls": 0}

    def mapper(
        headers: Sequence[str], rows: Sequence[Sequence[str]]
    ) -> Optional[List[str]]:
        if state["calls"] >= max_tables:
            return None
        samples = _sample_rows(rows, len(headers))
        key = _fingerprint(headers, samples)
        if key in cache:
            return cache[key]
        state["calls"] += 1
        result = normalize_table_headers(
            headers,
            rows,
            llm_callable=llm_callable,
            max_attempts=max_attempts,
        )
        cache[key] = result
        return result

    return mapper