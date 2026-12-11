"""Load document evidence and redact secret-like values before LLM use."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from importlib import metadata, util
from pathlib import Path
from typing import Any

from docx import Document

from core.docparse import (
    CODE_TABLE,
    FIELD_TABLE,
    GENERIC_DEFINITION_MARKERS,
    ParsedTable,
    classify_table,
    parse_docx,
    parse_table_matrix,
    section_heading_interface_code,
)
from core.reading_flow import PIPELINE_SIGNATURE, ReadingFlow, build_reading_flow
from ir_pipeline.document_format import (
    DocumentFormatError,
    describe_document_format,
    sniff_document_format,
)

LOGGER = logging.getLogger(__name__)

PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z ]+KEY-----.*?-----END [A-Z ]+KEY-----",
    re.IGNORECASE | re.DOTALL,
)
TOKEN_RE = re.compile(r"sk-[A-Za-z0-9_-]{12,}")
HEX_RE = re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{32,}(?![A-Za-z0-9])")
BASE64_RE = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{48,}={0,2}(?![A-Za-z0-9+/])")
LABELED_SECRET_RE = re.compile(
    r"(?P<label>(?:密钥值|私钥值|公钥值|secret|keyValue|privateKey|publicKey)\s*[:=：]\s*)"
    r"(?P<value>[^\s,;，；]+)",
    re.IGNORECASE,
)
REDACTED = "[REDACTED_KEY_VALUE]"

MAX_CONTEXT_CHARACTERS = 20_000
MAX_CONTEXT_PARAGRAPHS = 80
MAX_CONTEXT_TABLES = 12
MAX_CONTEXT_TABLE_ROWS = 120

_TOPIC_KEYWORDS = {
    "transactions": (
        "交易清单",
        "交易码",
        "交易代码",
        "交易名称",
        "接口代码",
        "接口编码",
        "接口名称",
        "入口类型",
        "entrytype",
    ),
    "codeTables": (
        "码表",
        "码值",
        "枚举",
        "代码表",
        "编码表",
        "数据字典",
        "codesetid",
        "dimensionname",
    ),
    "cryptography": (
        "加密",
        "解密",
        "加解密",
        "密钥",
        "公钥",
        "私钥",
        "sm2",
        "sm3",
        "sm4",
        "cipher",
        "signature",
    ),
    "communications": (
        "通讯",
        "通信",
        "入口",
        "http",
        "socket",
        "tcp",
        "endpoint",
        "messageformat",
        "characterencoding",
        "routingstrategy",
        "contenttype",
    ),
}

_TRANSACTION_EVIDENCE_RE = re.compile(
    r"交易\s*(?:码|代码|编码|编号)|接口\s*(?:码|代码|编码|编号|地址|说明|名称)|"
    r"服务\s*(?:码|代码|编码|编号|名称)|<\s*(?:service|serviceCode|jydm|jkdm|txCode)\b|"
    r"https?://|/open|/api|/service|请求(?:参数|报文|方式)|响应(?:参数|报文)|"
    r"[（(][A-Za-z][A-Za-z0-9_.-]{2,31}[）)]",
    re.IGNORECASE,
)

_FIELD_SECTION_MARKERS = (
    "字段",
    "参数",
    "请求",
    "响应",
    "应答",
    "入参",
    "出参",
    "返回",
    "request",
    "response",
)

_GLOBAL_SECTION_MARKERS = (
    "码表",
    "码值",
    "枚举",
    "数据字典",
    "加解密",
    "加密约束",
    "通讯与入口",
    "通信与入口",
)

_TEXT_FIELD_HEADER_NAMES = {
    "字段名",
    "字段名称",
    "参数名",
    "参数名称",
    "节点属性",
    "节点",
    "数据内容",
    "数据项",
    "要素名称",
    "属性名",
    "元素名",
    "元素名称",
}
_TEXT_FIELD_TYPE_NAMES = {
    "数据类型",
    "字段类型",
    "参数类型",
    "取值类型",
    "数据格式",
    "格式声明",
    "类型",
    "输入长度",
    "长度",
    "格式",
}
_TEXT_FIELD_REQUIRED_NAMES = {
    "是否必须",
    "是否必填",
    "是否必要",
    "必选标志",
    "必须",
    "必填",
    "必输",
}
_TEXT_FIELD_DESCRIPTION_NAMES = {
    "中文描述",
    "中文名称",
    "字段描述",
    "参数描述",
    "参数含义",
    "备注说明",
    "补充说明",
    "含义",
    "说明",
}
_TEXT_FIELD_IGNORE = {
    "项目",
    "方向",
    "报文方向",
    "报文类型",
    "参数方向",
    "body",
    "head",
    "detail",
    "request",
    "response",
    "请求报文",
    "响应报文",
    "应答报文",
    "输入格式",
    "输出格式",
    "报文体",
    "节点",
    "文件",
    "样例",
    "示例",
    "无",
}
_TEXT_TYPE_RE = re.compile(
    r"^(?:char|varchar|string|text|number|numeric|decimal|int|integer|long|"
    r"bool|boolean|date|datetime|timestamp|object|array|list|binary|bytes)"
    r"(?:\s*\([^)]*\))?\s*$",
    re.IGNORECASE,
)
_TEXT_TRANSACTION_CODE_RE = re.compile(
    r"(?:交易|接口|服务)\s*(?:代码|编码|编号|码)\s*[:：]?\s*"
    r"([A-Za-z][A-Za-z0-9_.-]{2,31}|\d{4,8})|"
    r"[（(]([A-Za-z][A-Za-z0-9_.-]{2,31}|\d{4,8})[）)]|"
    r"<\s*(?:service|serviceCode|jydm|jkdm|txCode)\s*>\s*"
    r"([A-Za-z][A-Za-z0-9_.-]{2,31})",
    re.IGNORECASE,
)
_TEXT_GENERIC_CODES = {
    "xml",
    "json",
    "char",
    "string",
    "request",
    "response",
    "head",
    "body",
    "https",
    "http",
    "webservice",
    "socket",
    "mq",
}


@dataclass(frozen=True)
class DocumentEvidence:
    source_name: str
    source_path: str
    text: str
    paragraphs: list[str]
    fragments: list[dict[str, Any]]
    tables: list[dict[str, Any]]
    field_tables: list[dict[str, Any]]
    code_tables: list[dict[str, Any]]
    samples: list[dict[str, Any]]
    redaction_count: int
    #: 文档中“命令字/方向/请求数据包/应答数据包”定义表解析出的数据包名。
    transaction_definitions: list[dict[str, Any]] = field(default_factory=list)
    #: XML 报文示例的根元素与子元素拼写，用于对齐注解大小写。
    xml_samples: list[dict[str, Any]] = field(default_factory=list)
    #: DOCX 归一化后的阅读流 Markdown（表格为块占位符）。
    markdown: str = ""
    #: 表格块 sidecar：二维矩阵、行列表头数、rowspan/colspan 与来源锚点。
    table_sidecar: list[dict[str, Any]] = field(default_factory=list)
    #: 有序块序列（heading/paragraph/table/figure/pagebreak）的轻量描述。
    reading_blocks: list[dict[str, Any]] = field(default_factory=list)
    #: 解析链路计数（不含正文），用于按层定位字段表在何处丢失。
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def general_payload(self) -> dict[str, Any]:
        """Return bounded transaction-list evidence for the legacy caller."""
        return self.topic_payload("transactions")

    def topic_payload(self, topic: str) -> dict[str, Any]:
        keywords = _TOPIC_KEYWORDS.get(topic)
        if keywords is None:
            raise ValueError(f"不支持的文档证据主题: {topic}")
        paragraphs = _topic_paragraphs(self.paragraphs, keywords)
        tables = _topic_tables(self.tables, keywords)
        return {
            "sourceName": self.source_name,
            "documentText": "\n".join(paragraphs),
            "tables": tables,
            "samples": _topic_samples(self.samples, keywords),
        }

    def field_payload(
        self,
        transaction_code: str,
        transaction_codes: list[str] | None = None,
    ) -> dict[str, Any]:
        known_codes = transaction_codes or [transaction_code]
        selected = [
            table
            for table in self.field_tables
            if table.get("transactionCode") == transaction_code
        ]
        paragraphs, tables, _fragments = _transaction_context(
            self.paragraphs,
            self.fragments,
            self.tables,
            transaction_code,
            known_codes,
        )
        return {
            "sourceName": self.source_name,
            "transactionCode": transaction_code,
            "fieldTables": selected,
            "documentText": "\n".join(paragraphs),
            "tables": tables,
            "samples": [
                sample
                for sample in self.samples
                if sample.get("interfaceCode") == transaction_code
            ],
        }

    def transaction_evidence(
        self,
        transaction_code: str,
        transaction_codes: list[str] | None = None,
    ) -> DocumentEvidence:
        known_codes = transaction_codes or [transaction_code]
        paragraphs, tables, fragments = _transaction_context(
            self.paragraphs,
            self.fragments,
            self.tables,
            transaction_code,
            known_codes,
        )
        field_tables = [
            table
            for table in self.field_tables
            if table.get("transactionCode") == transaction_code
        ]
        samples = [
            sample
            for sample in self.samples
            if sample.get("interfaceCode") == transaction_code
        ]
        table_text = [
            " | ".join(
                str(cell)
                for row in table.get("rows", [])
                for cell in (row.values() if isinstance(row, dict) else row)
            )
            for table in tables
        ]
        sample_text = [str(sample.get("rawText", "")) for sample in samples]
        scoped_text = "\n".join(
            item for item in [*paragraphs, *table_text, *sample_text] if item
        )
        return replace(
            self,
            text=scoped_text,
            paragraphs=paragraphs,
            fragments=fragments,
            tables=tables,
            field_tables=field_tables,
            code_tables=[],
            samples=samples,
            transaction_definitions=[
                definition
                for definition in self.transaction_definitions
                if definition.get("transactionCode") == transaction_code
            ],
            xml_samples=[
                sample
                for sample in self.xml_samples
                if sample.get("interfaceCode") == transaction_code
            ],
        )

    def code_payload(self) -> dict[str, Any]:
        payload = self.topic_payload("codeTables")
        payload["codeTables"] = self.code_tables
        return payload


def _redact_match(match: re.Match[str]) -> str:
    label = match.groupdict().get("label")
    return f"{label}{REDACTED}" if label else REDACTED


def redact_secret_literals(value: str) -> tuple[str, int]:
    """Redact likely secret values while retaining the surrounding evidence."""
    result = value
    count = 0
    for pattern in (PEM_BLOCK_RE, LABELED_SECRET_RE, TOKEN_RE, HEX_RE, BASE64_RE):
        result, replacements = pattern.subn(_redact_match, result)
        count += replacements
    return result, count


def contains_secret_literal(value: str) -> bool:
    return any(
        pattern.search(value)
        for pattern in (PEM_BLOCK_RE, TOKEN_RE, HEX_RE, BASE64_RE)
    )


def _clean(value: str) -> str:
    return " ".join((value or "").replace("\xa0", " ").split())


def _identifier_in_text(text: str, identifier: str) -> bool:
    if not identifier:
        return False
    return bool(
        re.search(
            rf"(?<![A-Za-z0-9_.-]){re.escape(identifier)}(?![A-Za-z0-9_.-])",
            text,
            re.IGNORECASE,
        )
    )


def _bounded_paragraphs(
    paragraphs: list[str], indices: set[int]
) -> list[str]:
    selected: list[str] = []
    character_count = 0
    for index in sorted(indices):
        if index < 0 or index >= len(paragraphs):
            continue
        paragraph = paragraphs[index]
        additional = len(paragraph) + (1 if selected else 0)
        if selected and character_count + additional > MAX_CONTEXT_CHARACTERS:
            break
        selected.append(paragraph)
        character_count += additional
        if len(selected) >= MAX_CONTEXT_PARAGRAPHS:
            break
    return selected


def _topic_paragraphs(
    paragraphs: list[str], keywords: tuple[str, ...]
) -> list[str]:
    matched = {
        index
        for index, paragraph in enumerate(paragraphs)
        if any(keyword in paragraph.casefold() for keyword in keywords)
    }
    if not matched and keywords == _TOPIC_KEYWORDS["transactions"]:
        # Some DOCX files flatten tables into one paragraph per cell. In that
        # layout there is no literal "交易清单" heading, but URLs, service
        # tags, and request/response headings still provide useful anchors.
        matched = {
            index
            for index, paragraph in enumerate(paragraphs)
            if _TRANSACTION_EVIDENCE_RE.search(paragraph)
        }
        if not matched:
            # Never send an empty transaction context. The bounded prefix is
            # still preferable to asking the model to invent a transaction
            # list from no evidence at all.
            matched = set(range(min(len(paragraphs), 320)))
    expanded = {
        nearby
        for index in matched
        for nearby in range(max(0, index - 2), min(len(paragraphs), index + 5))
    }
    return _bounded_paragraphs(paragraphs, expanded)


def _transaction_anchor(paragraphs: list[str], transaction_code: str) -> int | None:
    candidates: list[tuple[int, int]] = []
    for index, paragraph in enumerate(paragraphs):
        if not _identifier_in_text(paragraph, transaction_code):
            continue
        normalized = paragraph.casefold()
        score = int(len(paragraph) <= 160)
        score += 4 * int(any(marker in normalized for marker in _FIELD_SECTION_MARKERS))
        score += 3 * int(
            any(marker in normalized for marker in ("交易", "接口", "服务"))
        )
        score += 2 * int(bool(re.match(r"^\s*(?:#+\s*)?\d*(?:\.\d+)*\s*\S", paragraph)))
        candidates.append((score, index))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], -item[1]))[1]


def _global_section_boundary(paragraphs: list[str], start: int) -> int | None:
    for index in range(start + 1, len(paragraphs)):
        paragraph = paragraphs[index].strip()
        normalized = re.sub(r"^\s*(?:#+\s*)?\d*(?:\.\d+)*\s*", "", paragraph)
        heading_like = paragraph.startswith("#") or (
            not paragraph.startswith(("-", "*")) and len(normalized) <= 40
        )
        if heading_like and any(
            marker in normalized.casefold() for marker in _GLOBAL_SECTION_MARKERS
        ):
            return index
    return None


def _transaction_paragraphs(
    paragraphs: list[str],
    transaction_code: str,
    transaction_codes: list[str],
) -> list[str]:
    anchor = _transaction_anchor(paragraphs, transaction_code)
    if anchor is None:
        return []

    other_anchors = [
        candidate
        for code in transaction_codes
        if code.casefold() != transaction_code.casefold()
        for candidate in [_transaction_anchor(paragraphs, code)]
        if candidate is not None and candidate > anchor
    ]
    boundaries = [*other_anchors]
    global_boundary = _global_section_boundary(paragraphs, anchor)
    if global_boundary is not None:
        boundaries.append(global_boundary)
    section_end = min(boundaries) if boundaries else len(paragraphs)
    indices = set(range(anchor, section_end))

    # Keep short references such as the transaction list entry even when the
    # detailed field section starts later in the document.
    for index, paragraph in enumerate(paragraphs):
        if _identifier_in_text(paragraph, transaction_code):
            indices.add(index)
            for nearby in range(max(0, index - 1), min(len(paragraphs), index + 2)):
                if not any(
                    code.casefold() != transaction_code.casefold()
                    and _identifier_in_text(paragraphs[nearby], code)
                    for code in transaction_codes
                ):
                    indices.add(nearby)
    return _bounded_paragraphs(paragraphs, indices)


def _transaction_context(
    paragraphs: list[str],
    fragments: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    transaction_code: str,
    transaction_codes: list[str],
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    anchor = _transaction_anchor(paragraphs, transaction_code)
    ordered_fragments = (
        fragments
        if len(fragments) == len(paragraphs)
        and all(isinstance(item.get("blockOrdinal"), int) for item in fragments)
        else []
    )
    if anchor is None or not ordered_fragments:
        selected_paragraphs = _transaction_paragraphs(
            paragraphs, transaction_code, transaction_codes
        )
        selected_tables = _transaction_tables(tables, transaction_code)
        selected_text = set(selected_paragraphs)
        selected_fragments = [
            item for item in fragments if item.get("text") in selected_text
        ]
        return selected_paragraphs, selected_tables, selected_fragments

    start_block = int(ordered_fragments[anchor]["blockOrdinal"])
    other_anchors = [
        candidate
        for code in transaction_codes
        if code.casefold() != transaction_code.casefold()
        for candidate in [_transaction_anchor(paragraphs, code)]
        if candidate is not None and candidate > anchor
    ]
    boundaries = [*other_anchors]
    global_boundary = _global_section_boundary(paragraphs, anchor)
    if global_boundary is not None:
        boundaries.append(global_boundary)
    end_block = (
        int(ordered_fragments[min(boundaries)]["blockOrdinal"])
        if boundaries
        else None
    )
    selected_fragment_indices = {
        index
        for index, fragment in enumerate(ordered_fragments)
        if int(fragment["blockOrdinal"]) >= start_block
        and (end_block is None or int(fragment["blockOrdinal"]) < end_block)
    }
    for index, paragraph in enumerate(paragraphs):
        if _identifier_in_text(paragraph, transaction_code):
            selected_fragment_indices.add(index)
            for nearby in range(max(0, index - 1), min(len(paragraphs), index + 2)):
                if not any(
                    code.casefold() != transaction_code.casefold()
                    and _identifier_in_text(paragraphs[nearby], code)
                    for code in transaction_codes
                ):
                    selected_fragment_indices.add(nearby)
    selected_paragraphs = _bounded_paragraphs(
        paragraphs, selected_fragment_indices
    )
    selected_text = set(selected_paragraphs)
    selected_fragments = [
        item for item in ordered_fragments if item.get("text") in selected_text
    ]
    selected_tables = [
        _limited_table(table)
        for table in tables
        if (
            isinstance(table.get("blockOrdinal"), int)
            and int(table["blockOrdinal"]) >= start_block
            and (end_block is None or int(table["blockOrdinal"]) < end_block)
        )
        or (
            not isinstance(table.get("blockOrdinal"), int)
            and _identifier_in_text(_table_search_text(table), transaction_code)
        )
    ][:MAX_CONTEXT_TABLES]
    return selected_paragraphs, selected_tables, selected_fragments


def _limited_table(table: dict[str, Any]) -> dict[str, Any]:
    result = dict(table)
    rows = table.get("rows")
    if isinstance(rows, list):
        result["rows"] = rows[:MAX_CONTEXT_TABLE_ROWS]
    return result


def _table_search_text(table: dict[str, Any]) -> str:
    values: list[str] = []
    for key in ("title", "contextBefore", "contextAfter"):
        value = table.get(key)
        if isinstance(value, str):
            values.append(value)
        elif isinstance(value, list):
            values.extend(str(item) for item in value)
    for row in table.get("rows", []):
        if isinstance(row, dict):
            values.extend(str(item) for item in row.values())
        elif isinstance(row, list):
            values.extend(str(item) for item in row)
    return " ".join(values)


def _topic_tables(
    tables: list[dict[str, Any]], keywords: tuple[str, ...]
) -> list[dict[str, Any]]:
    selected = [
        _limited_table(table)
        for table in tables
        if any(keyword in _table_search_text(table).casefold() for keyword in keywords)
    ]
    return selected[:MAX_CONTEXT_TABLES]


def _transaction_tables(
    tables: list[dict[str, Any]], transaction_code: str
) -> list[dict[str, Any]]:
    selected = [
        _limited_table(table)
        for table in tables
        if _identifier_in_text(_table_search_text(table), transaction_code)
    ]
    return selected[:MAX_CONTEXT_TABLES]


def _topic_samples(
    samples: list[dict[str, Any]], keywords: tuple[str, ...]
) -> list[dict[str, Any]]:
    selected = [
        sample
        for sample in samples
        if any(keyword in str(sample).casefold() for keyword in keywords)
    ]
    return selected[:MAX_CONTEXT_TABLES]


def _text_transaction_code(text: str) -> str | None:
    for match in _TEXT_TRANSACTION_CODE_RE.finditer(text):
        candidate = next((group for group in match.groups() if group), "").strip()
        if candidate and candidate.casefold() not in _TEXT_GENERIC_CODES:
            return candidate
    return None


def _text_field_name(text: str) -> bool:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,63}", text):
        return False
    if text.casefold() in _TEXT_GENERIC_CODES or _TEXT_TYPE_RE.fullmatch(text):
        return False
    if text.upper() in {"M", "Y", "N", "YES", "NO", "TRUE", "FALSE"}:
        return False
    return True


def _text_field_tables(paragraphs: list[str]) -> list[dict[str, Any]]:
    """Recover simple DOCX tables flattened into one paragraph per cell."""
    if not paragraphs:
        return []
    current_code: str | None = None
    current_direction: str | None = None
    result: list[dict[str, Any]] = []
    index = 0
    while index < len(paragraphs):
        text = paragraphs[index].strip()
        if _split_delimited_row(text) is not None:
            # 制表符/管道分隔的行交给列结构还原通道，避免被当成单元格流。
            index += 1
            continue
        discovered = _text_transaction_code(text)
        if discovered and (
            "接口" in text
            or "交易" in text
            or "服务" in text
            or "service" in text.casefold()
            or (("(" in text or "（" in text) and len(text) <= 120)
        ):
            current_code = discovered
        elif text in {"接口报文规范", "交易报文头", "技术说明", "公共接口"}:
            # Common header/technical tables are not owned by one business
            # transaction. Do not inherit a code from a table of contents.
            current_code = None
        lowered = text.casefold()
        if any(term in lowered for term in ("请求", "输入", "request")):
            current_direction = "request"
        elif any(term in lowered for term in ("响应", "应答", "输出", "response")):
            current_direction = "response"

        header_seen = text in _TEXT_FIELD_HEADER_NAMES
        if not header_seen:
            index += 1
            continue
        window = paragraphs[index : index + 8]
        has_type = any(item in _TEXT_FIELD_TYPE_NAMES for item in window)
        has_required = any(item in _TEXT_FIELD_REQUIRED_NAMES for item in window)
        has_description = any(
            item in _TEXT_FIELD_DESCRIPTION_NAMES for item in window
        )
        if not (
            has_type
            and (has_required or has_description)
            and current_code
        ):
            index += 1
            continue

        headers_end = index + 1
        while headers_end < len(paragraphs):
            marker = paragraphs[headers_end]
            if marker in _TEXT_FIELD_TYPE_NAMES | _TEXT_FIELD_REQUIRED_NAMES | _TEXT_FIELD_DESCRIPTION_NAMES:
                headers_end += 1
                continue
            if marker in _TEXT_FIELD_HEADER_NAMES:
                headers_end += 1
                continue
            break
        rows_by_direction: dict[str | None, list[dict[str, str]]] = {}
        cursor = headers_end
        active_direction = current_direction
        while cursor < len(paragraphs):
            value = paragraphs[cursor].strip()
            if not value:
                cursor += 1
                continue
            if value in {"请求报文", "请求内容", "入参", "Request"}:
                active_direction = "request"
                cursor += 1
                continue
            if value in {"响应报文", "响应内容", "应答内容", "出参", "Response"}:
                active_direction = "response"
                cursor += 1
                continue
            if value in _TEXT_FIELD_HEADER_NAMES and cursor != index:
                break
            if (
                value in {"示例数据", "示例", "样例", "文件", "无"}
                or any(marker in value for marker in ("示例数据", "请求示例", "响应示例"))
            ):
                break
            if _text_transaction_code(value) and (
                "接口" in value or "交易" in value or "服务" in value
            ):
                break
            if not _text_field_name(value):
                cursor += 1
                continue

            field_name = value
            cursor += 1
            values: list[str] = []
            while cursor < len(paragraphs):
                candidate = paragraphs[cursor].strip()
                if _text_field_name(candidate) or candidate in _TEXT_FIELD_HEADER_NAMES:
                    break
                if candidate in {
                    "请求报文",
                    "请求内容",
                    "入参",
                    "Request",
                    "响应报文",
                    "响应内容",
                    "应答内容",
                    "出参",
                    "Response",
                }:
                    break
                if (
                    candidate in {"示例数据", "示例", "样例", "文件", "无"}
                    or any(
                        marker in candidate
                        for marker in ("示例数据", "请求示例", "响应示例")
                    )
                ):
                    break
                values.append(candidate)
                cursor += 1
            if not values:
                continue
            document_type = next(
                (item for item in values if _TEXT_TYPE_RE.fullmatch(item)),
                "文档未明确",
            )
            required = next(
                (
                    item
                    for item in values
                    if item.casefold() in {"m", "y", "yes", "true", "是", "必填", "必输"}
                ),
                "",
            )
            description = next(
                (
                    item
                    for item in values
                    if item not in {document_type, required}
                    and not re.match(r"^[A-Za-z0-9]+\s*[:：]", item)
                ),
                field_name,
            )
            notes = [
                item
                for item in values
                if item not in {document_type, required, description}
            ]
            row: dict[str, str] = {
                "字段名称": field_name,
                "中文描述": description,
                "数据类型": document_type,
                "是否必须": required,
            }
            if notes:
                row["备注"] = "；".join(notes)
            rows_by_direction.setdefault(active_direction, []).append(row)

        for direction, rows in rows_by_direction.items():
            if not rows:
                continue
            result.append(
                {
                    "tableIndex": f"text-{index}-{direction or 'unknown'}",
                    "title": f"{current_code} {direction or ''}".strip(),
                    "transactionCode": current_code,
                    "direction": direction,
                    "headers": ["字段名称", "中文描述", "数据类型", "是否必须", "备注"],
                    "rows": rows,
                }
            )
        index = max(cursor, index + 1)
    return result + _delimited_field_tables(paragraphs)


def _split_delimited_row(text: str) -> list[str] | None:
    """Return cells when a paragraph line carries tab/pipe separated columns."""
    if "\t" in text:
        parts = text.split("\t")
    elif text.count("|") >= 2:
        parts = text.strip().strip("|").split("|")
    else:
        return None
    cells = [_clean(part) for part in parts]
    if sum(1 for cell in cells if cell) < 2:
        return None
    return cells


def _rows_to_records(
    headers: list[str], rows: list[list[str]]
) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    for row in rows:
        record: dict[str, str] = {}
        for index, header in enumerate(headers):
            value = row[index] if index < len(row) else ""
            if header in record and not value:
                continue
            key = header
            suffix = 2
            while key in record:
                key = f"{header}#{suffix}"
                suffix += 1
            record[key] = value
        if any(record.values()):
            records.append(record)
    return records


def _record_direction(record: dict[str, str], titles: list[str]) -> str | None:
    for row in (record, {str(index): value for index, value in enumerate(titles)}):
        for value in row.values():
            lowered = str(value).casefold()
            if any(term in lowered for term in ("请求", "输入", "request")):
                return "request"
            if any(term in lowered for term in ("响应", "应答", "输出", "response")):
                return "response"
    return None


def _delimited_field_tables(paragraphs: list[str]) -> list[dict[str, Any]]:
    """Re-align paragraphs that kept their tab/pipe columns into field tables."""
    result: list[dict[str, Any]] = []
    run: list[list[str]] = []
    run_start: int | None = None
    run_code: str | None = None
    run_direction: str | None = None
    current_code: str | None = None
    current_direction: str | None = None

    def flush() -> None:
        nonlocal run, run_start, run_code, run_direction
        if len(run) < 2 or run_start is None:
            run, run_start, run_code, run_direction = [], None, None, None
            return
        matrix = [
            row for row in run if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in row)
        ]
        start = run_start
        run, run_start = [], None
        if len(matrix) < 2:
            run_code = run_direction = None
            return
        headers, rows = parse_table_matrix(matrix)
        code = run_code
        direction = run_direction
        if classify_table(headers) != FIELD_TABLE:
            run_code = run_direction = None
            return
        records = _rows_to_records(headers, rows)
        if not records:
            run_code = run_direction = None
            return
        if code is None:
            for row in matrix:
                for cell in row:
                    code = _text_transaction_code(cell)
                    if code:
                        break
                if code:
                    break
        if code is None:
            # 没有交易锚点的普通管道文本不作为字段证据。
            run_code = run_direction = None
            return
        if direction is None:
            direction = _record_direction(records[0], headers)
        title = f"{code or '文本表格'} {direction or ''}".strip()
        result.append(
            {
                "tableIndex": f"text-matrix-{start}",
                "title": title,
                "transactionCode": code,
                "direction": direction,
                "headers": headers,
                "rows": records,
                "channel": "text",
                "confidence": 0.6,
            }
        )
        run_code = run_direction = None

    for index, paragraph in enumerate(paragraphs):
        text = paragraph.strip()
        discovered = _text_transaction_code(text)
        if discovered and (
            "接口" in text
            or "交易" in text
            or "服务" in text
            or "service" in text.casefold()
        ):
            current_code = discovered
        else:
            section_code = section_heading_interface_code(text)
            if section_code:
                current_code = section_code
        lowered = text.casefold()
        if any(term in lowered for term in ("请求", "输入", "request")):
            current_direction = "request"
        elif any(term in lowered for term in ("响应", "应答", "输出", "response")):
            current_direction = "response"
        cells = _split_delimited_row(text)
        if cells is None:
            flush()
            continue
        row_direction = _record_direction(
            {str(position): cell for position, cell in enumerate(cells)}, []
        )
        if run:
            width = len(run[0])
            if len(cells) < width:
                cells = cells + [""] * (width - len(cells))
            elif len(cells) > width:
                cells = [*cells[: width - 1], "\t".join(cells[width - 1 :])]
            if row_direction and run_direction and row_direction != run_direction:
                header = run[0]
                flush()
                # 同一张物理表里“输入/输出”两段共用表头，重排后拆成两张逻辑表。
                run = [header]
                run_start = index
                run_code = current_code
                run_direction = row_direction
        if not run:
            run_start = index
            run_code = current_code
            run_direction = current_direction or row_direction
        run.append(cells)
        if row_direction:
            run_direction = row_direction
    flush()
    return result


_DIRECTION_LABEL_MAX = 24


def _visual_direction(text: str) -> str | None:
    """Only short labels such as 请求内容/应答内容 flip the direction."""
    stripped = (text or "").strip()
    if not stripped or len(stripped) > _DIRECTION_LABEL_MAX:
        return None
    lowered = stripped.casefold()
    if any(term in lowered for term in ("请求", "输入", "request")):
        return "request"
    if any(term in lowered for term in ("响应", "应答", "输出", "response")):
        return "response"
    return None


def _figure_visual_items(blocks: list[Any]) -> list[dict[str, Any]]:
    """Attach the surrounding section/direction context to each figure OCR."""
    items: list[dict[str, Any]] = []
    transaction_code: str | None = None
    heading = ""
    section_heading = ""
    direction: str | None = None
    for block in blocks:
        if block.kind in {"heading", "paragraph"} and block.text:
            text = block.text.strip()
            discovered = _text_transaction_code(text)
            section_code = None
            if discovered and any(term in text for term in ("接口", "交易", "服务")):
                transaction_code = discovered
            else:
                section_code = section_heading_interface_code(text)
                if section_code:
                    transaction_code = section_code
            detected = _visual_direction(text)
            if detected:
                direction = detected
            if block.kind == "heading":
                heading = text
                if discovered or section_code or _section_id(text):
                    # Direction labels such as 请求内容 must not overwrite the
                    # numbered interface heading that owns the table.
                    section_heading = text
            continue
        if block.kind != "figure" or block.figure is None:
            continue
        figure = block.figure
        rows = figure.get("ocrRows") or []
        text = block.text or figure.get("ocrText") or ""
        if not rows and not text:
            continue
        try:
            confidence = float(figure.get("ocrConfidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        items.append(
            {
                "blockOrdinal": block.ordinal,
                "anchor": block.anchor,
                "transactionCode": transaction_code,
                "contextHeading": section_heading or heading,
                "direction": direction,
                "confidence": confidence,
                "rows": rows,
                "text": text,
                "engine": figure.get("ocrEngine") or "",
                "error": figure.get("ocrError") or "",
            }
        )
    return items


def _visual_field_tables(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Visual channel: rebuild field tables from OCR-reconstructed matrices.

    Each item carries the nearest section heading and request/response label so
    an image-only table keeps the same transaction attribution as a native one.
    """
    if not items:
        return []
    result: list[dict[str, Any]] = []
    for position, item in enumerate(items):
        rows = item.get("rows") or []
        text = str(item.get("text") or "")
        if not rows and not text:
            continue
        lines: list[str] = []
        heading = str(item.get("contextHeading") or "")
        if heading:
            lines.append(heading)
        code = str(item.get("transactionCode") or "")
        if code:
            lines.append(f"接口代码：{code}")
        direction = item.get("direction")
        if direction:
            lines.append("请求内容" if direction == "request" else "应答内容")
        if rows:
            lines.extend("\t".join(str(cell) for cell in row) for row in rows)
        else:
            lines.extend(line for line in text.splitlines() if line.strip())
        for table in _delimited_field_tables(lines):
            table["channel"] = "visual"
            try:
                table["confidence"] = float(item.get("confidence") or 0.5)
            except (TypeError, ValueError):
                table["confidence"] = 0.5
            table["tableIndex"] = (
                f"visual-{item.get('blockOrdinal', position)}-"
                f"{table.get('tableIndex')}"
            )
            if not table.get("transactionCode") and code:
                table["transactionCode"] = code
            if not table.get("direction") and direction:
                table["direction"] = direction
            resolved_code = str(table.get("transactionCode") or "")
            table.setdefault(
                "identifierSource",
                "SECTION_HEADING"
                if resolved_code.startswith("SECTION_")
                else ("TRANSACTION_CODE" if resolved_code else None),
            )
            table["contextHeading"] = heading
            table["messageSection"] = None
            table["frameSection"] = None
            label = "请求内容" if table.get("direction") == "request" else (
                "应答内容" if table.get("direction") == "response" else ""
            )
            table["title"] = f"{heading or resolved_code} {label}".strip()
            result.append(table)
    return result


def _field_name_from_row(row: dict[str, Any]) -> str:
    for key in ("字段名称", "字段名称#2", "参数名", "数据内容", "数据项"):
        value = str(row.get(key) or "").strip()
        if value:
            return re.sub(r"\s+", "", value).casefold()
    return ""


def _fuse_field_tables(
    *channels: tuple[float, str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Merge evidence channels by confidence instead of choosing one channel.

    The first (highest-confidence) channel keeps its table boundaries because
    continuation tables depend on them. Lower-confidence channels only fill
    missing transactions/directions or add field rows not seen before.
    """
    result: list[dict[str, Any]] = []
    primary: dict[tuple[str, str], dict[str, Any]] = {}
    for channel_index, (confidence, channel, tables) in enumerate(channels):
        for table in tables:
            item = dict(table)
            item.setdefault("channel", channel)
            item.setdefault("confidence", confidence)
            key = (
                str(item.get("transactionCode") or ""),
                str(item.get("direction") or ""),
            )
            if channel_index == 0:
                result.append(item)
                primary.setdefault(key, item)
                continue
            anchor = primary.get(key)
            if anchor is None:
                result.append(item)
                primary[key] = item
                continue
            known = {
                _field_name_from_row(row) for row in anchor.get("rows", [])
            }
            extra = [
                row
                for row in item.get("rows", [])
                if _field_name_from_row(row) and _field_name_from_row(row) not in known
            ]
            if extra:
                anchor.setdefault("rows", []).extend(extra)
                anchor.setdefault("mergedChannels", []).append(channel)
    return result


def _raw_docx_tables(flow: ReadingFlow) -> list[dict[str, Any]]:
    blocks = flow.blocks
    result: list[dict[str, Any]] = []
    table_index = 0
    for position, block in enumerate(blocks):
        if block.kind != "table" or block.table is None:
            continue
        before = [
            item.text
            for item in blocks[max(0, position - 7) : position]
            if item.kind in {"heading", "paragraph", "figure"} and item.text
        ][-4:]
        after = [
            item.text
            for item in blocks[position + 1 : position + 5]
            if item.kind in {"heading", "paragraph", "figure"} and item.text
        ][:2]
        result.append(
            {
                "index": table_index,
                "blockOrdinal": block.ordinal,
                "sourceLocation": f"DOCX 表格 {table_index + 1}",
                "rows": [list(row) for row in block.table.rows],
                "contextBefore": before,
                "contextAfter": after,
            }
        )
        table_index += 1
    return result


_SECTION_CODE_RE = re.compile(r"(?<!\d)(\d+)\.(\d+)(?!\d)")
_SECTION_TITLE_RE = re.compile(r"^\s*(\d+)\.(\d+)\s*[.．、]?\s*\S")
_HTTP_PATH_SEGMENT_RE = re.compile(
    r"https?://[^\s/]+/(?:[^\s/?#]+/)*([A-Za-z][A-Za-z0-9_.-]{1,31})(?=[/?#\s]|$)",
    re.IGNORECASE,
)
_NON_CODE_PATH_TOKENS = frozenset(
    {"api", "apis", "rest", "http", "https", "port", "index", "v1", "v2", "v3", "xxx"}
)


def _section_id(title: str) -> str | None:
    match = _SECTION_CODE_RE.search(title or "")
    if not match:
        return None
    return f"{match.group(1)}.{match.group(2)}"


def _section_transaction_code(title: str) -> str | None:
    """Derive a section-scoped code from a request/response or interface heading.

    Sections such as "消息头格式" or "消息类型" describe the frame, not a
    transaction; promoting them to SECTION_* codes would create phantom trades.
    Sections such as "一般性请求数据" describe a shared payload definition
    instead of one business transaction, so they get no section code either.
    """
    if any(marker in title for marker in GENERIC_DEFINITION_MARKERS):
        return None
    if not any(term in title for term in ("请求", "应答", "响应")):
        # 文档没有交易码和接口地址时，接口小节标题（如“4.1. 查询…”）就是
        # 唯一可追溯的标识来源，与 docparse 的派生规则保持一致。
        return section_heading_interface_code(title)
    section = _section_id(title)
    return f"SECTION_{section.replace('.', '_')}" if section else None


def document_http_tokens(paragraphs: list[str]) -> list[str]:
    tokens: list[str] = []
    for text in paragraphs:
        for match in _HTTP_PATH_SEGMENT_RE.finditer(str(text)):
            token = match.group(1)
            if token.casefold() in _NON_CODE_PATH_TOKENS:
                continue
            if token not in tokens:
                tokens.append(token)
    return tokens


def _section_http_tokens(paragraphs: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    current: str | None = None
    for text in paragraphs:
        title_match = _SECTION_TITLE_RE.match(str(text))
        if title_match:
            current = f"{title_match.group(1)}.{title_match.group(2)}"
        if not current:
            continue
        for match in _HTTP_PATH_SEGMENT_RE.finditer(str(text)):
            token = match.group(1)
            if token.casefold() in _NON_CODE_PATH_TOKENS:
                continue
            mapping.setdefault(current, token)
    return mapping


def _field_table_evidence(
    table: ParsedTable,
    section_http_tokens: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    headers = table.headers
    if (
        "字段名称" in headers
        and headers.index("字段名称") == len(headers) - 1
        and len(headers) != len(set(headers))
    ):
        # 跨页被 Word 拆坏的续页会重复表头并把字段名挤到末列，这些行不是字段定义。
        return []
    records = table.records()
    section_id = _section_id(table.title)
    section_code = table.interface_code
    identifier_source: str | None = table.identifier_source or (
        "SECTION_HEADING"
        if str(section_code or "").startswith("SECTION_")
        else ("TRANSACTION_CODE" if section_code else None)
    )
    if not section_code and table.section != "HEAD":
        token = (section_http_tokens or {}).get(section_id or "")
        if token:
            section_code = token.upper()
            identifier_source = "HTTP_ROUTE"
        else:
            section_code = _section_transaction_code(table.title)
            if section_code:
                identifier_source = "SECTION_HEADING"
    directions = table.row_directions
    if len(directions) != len(records):
        directions = [table.direction for _record in records]
    elif table.direction:
        # 行方向缺失（跨页续表常见）时继承整表方向，避免字段被丢弃。
        directions = [item or table.direction for item in directions]
    grouped: dict[str | None, list[dict[str, str]]] = {}
    for direction, record in zip(directions, records):
        grouped.setdefault(direction, []).append(record)

    result: list[dict[str, Any]] = []
    for direction, rows in grouped.items():
        title = table.title
        if len(grouped) > 1 and direction:
            label = "请求内容" if direction == "request" else "应答内容"
            # 章节号派生的标识不是人能读的名称，标题仍用接口小节标题，
            # 否则交易名会退化成 SECTION_4_1。
            anchor = (
                table.interface_name
                or (
                    table.title
                    if str(table.interface_code or "").startswith("SECTION_")
                    else (table.interface_code or table.title)
                )
            )
            title = f"{anchor} {label}".strip()
        result.append(
            {
                "tableIndex": table.index,
                "title": title,
                "transactionCode": section_code,
                "identifierSource": identifier_source,
                "direction": direction,
                "messageSection": table.section,
                "frameSection": table.frame_section,
                "contextHeading": table.heading,
                "headers": table.headers,
                "rows": rows,
            }
        )
    return result


@lru_cache(maxsize=1)
def _runtime_diagnostics() -> dict[str, Any]:
    """Report library availability once per process (counts only, no content)."""
    try:
        docx_version = metadata.version("python-docx")
    except metadata.PackageNotFoundError:
        docx_version = "unknown"
    return {
        "pythonDocx": docx_version,
        "ocrEngineAvailable": util.find_spec("rapidocr") is not None,
        "onnxRuntimeAvailable": util.find_spec("onnxruntime") is not None,
    }


def _log_parse_diagnostics(
    source: Path, diagnostics: dict[str, Any]
) -> None:
    LOGGER.info(
        "文档解析诊断 source=%s pipeline=%s paragraphs=%s headings=%s blocks=%s "
        "figureBlocks=%s tableBlocks=%s structure=%s text=%s visual=%s fused=%s "
        "fieldTables=%s withCode=%s noCode=%s sectionDerived=%s noDirection=%s "
        "emptyRows=%s irrelevant=%s "
        "xmlSampleTables=%s transactionCodes=%s ocrEnabled=%s pythonDocx=%s "
        "ocrEngineAvailable=%s",
        source.name,
        diagnostics.get("pipeline"),
        diagnostics.get("paragraphs"),
        diagnostics.get("headings"),
        diagnostics.get("blocks"),
        diagnostics.get("figureBlocks"),
        diagnostics.get("tableBlocks"),
        diagnostics.get("structureFieldTables"),
        diagnostics.get("textChannelFieldTables"),
        diagnostics.get("visualChannelFieldTables"),
        diagnostics.get("fusedFieldTables"),
        diagnostics.get("fieldTables"),
        diagnostics.get("fusedWithCode"),
        diagnostics.get("fusedWithoutCode"),
        diagnostics.get("fieldTablesSectionDerived"),
        diagnostics.get("fusedWithoutDirection"),
        diagnostics.get("fieldTablesWithoutRows"),
        diagnostics.get("irrelevantTables"),
        diagnostics.get("xmlSampleTables"),
        diagnostics.get("transactionCodes"),
        diagnostics.get("ocrEnabled"),
        diagnostics.get("pythonDocx"),
        diagnostics.get("ocrEngineAvailable"),
    )
    headers = diagnostics.get("unrecognizedHeaders") or []
    if headers:
        LOGGER.info(
            "文档未识别表头样本 source=%s rowCounts=%s headers=%s",
            source.name,
            diagnostics.get("unrecognizedRowCounts"),
            headers,
        )


def load_document_evidence(
    path: Path,
    *,
    header_mapper: Any | None = None,
    ocr_callable: Any | None = None,
) -> DocumentEvidence:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"接口文档不存在: {resolved}")

    markdown = ""
    table_sidecar: list[dict[str, Any]] = []
    reading_blocks: list[dict[str, Any]] = []
    diagnostics: dict[str, Any] = {}

    if resolved.suffix.lower() == ".docx":
        kind = sniff_document_format(resolved)
        if kind != "docx":
            raise DocumentFormatError(describe_document_format(kind))
        document = Document(resolved)
        flow = build_reading_flow(document, ocr_callable=ocr_callable)
        paragraph_items: list[tuple[int, int, str, str]] = []
        paragraph_ordinal = 0
        for block in flow.blocks:
            if block.kind not in {"heading", "paragraph", "figure"}:
                continue
            if not block.text:
                continue
            paragraph_ordinal += 1
            paragraph_items.append(
                (
                    paragraph_ordinal,
                    block.ordinal,
                    block.text,
                    "figure" if block.kind == "figure" else "paragraph",
                )
            )
        paragraphs = [text for _, _, text, _kind in paragraph_items]
        text_paragraphs = [
            text for _, _, text, kind in paragraph_items if kind != "figure"
        ]
        visual_items = _figure_visual_items(flow.blocks)
        fragments = [
            {
                "fragmentId": f"P{index:04d}",
                "kind": fragment_kind,
                "ordinal": index,
                "blockOrdinal": block_ordinal,
                "sourceLocation": f"DOCX 段落 {index}",
                "text": text,
            }
            for index, block_ordinal, text, fragment_kind in paragraph_items
        ]
        raw_tables = _raw_docx_tables(flow)
        markdown = flow.markdown
        table_sidecar = list(flow.sidecar)
        reading_blocks = [block.as_dict() for block in flow.blocks]
        parsed = parse_docx(
            resolved,
            header_mapper=header_mapper,
            document=document,
            reading_flow=flow,
        )
        section_http_tokens = _section_http_tokens(paragraphs)
        transaction_definitions = [
            {
                "tableIndex": table.index,
                "transactionCode": table.interface_code,
                "direction": table.transaction_definition.get("direction"),
                "requestPayloadName": table.transaction_definition.get(
                    "requestPayload"
                ),
                "responsePayloadName": table.transaction_definition.get(
                    "responsePayload"
                ),
                "contextHeading": table.heading,
            }
            for table in parsed.transaction_definitions
        ]
        xml_samples = [
            {
                "interfaceCode": sample.interface_code,
                "contextHeading": sample.context_heading,
                "root": sample.root,
                "elements": list(sample.elements),
                "direction": sample.direction,
                "rawText": sample.raw_text,
            }
            for sample in parsed.xml_samples
        ]
        for sample in xml_samples:
            if not sample["interfaceCode"]:
                # 报文样例常放在字段表之后，本身不带交易码，按所在章节补全。
                token = section_http_tokens.get(
                    _section_id(sample["contextHeading"]) or ""
                )
                if token:
                    sample["interfaceCode"] = token.upper()
        structure_field_tables = [
            item
            for table in parsed.tables
            if table.kind == FIELD_TABLE
            for item in _field_table_evidence(table, section_http_tokens)
        ]
        text_field_tables = _text_field_tables(text_paragraphs)
        visual_field_tables = _visual_field_tables(visual_items)
        field_tables = _fuse_field_tables(
            (0.9, "structure", structure_field_tables),
            (0.6, "text", text_field_tables),
            (0.5, "visual", visual_field_tables),
        )
        diagnostics = dict(parsed.diagnostics)
        diagnostics.update(
            {
                "pipeline": PIPELINE_SIGNATURE,
                "blocks": len(flow.blocks),
                "figureBlocks": sum(
                    1 for block in flow.blocks if block.kind == "figure"
                ),
                "ocrEnabled": ocr_callable is not None,
                "structureFieldTables": len(structure_field_tables),
                "textChannelFieldTables": len(text_field_tables),
                "visualChannelFieldTables": len(visual_field_tables),
                "fusedFieldTables": len(field_tables),
                "fusedWithCode": sum(
                    1
                    for table in field_tables
                    if str(table.get("transactionCode") or "").strip()
                ),
                "fusedWithoutCode": sum(
                    1
                    for table in field_tables
                    if not str(table.get("transactionCode") or "").strip()
                ),
                "fusedWithoutDirection": sum(
                    1 for table in field_tables if not table.get("direction")
                ),
                "fusedRows": sum(
                    len(table.get("rows") or []) for table in field_tables
                ),
                "transactionCodes": len(
                    {
                        str(table.get("transactionCode") or "").strip()
                        for table in field_tables
                        if str(table.get("transactionCode") or "").strip()
                    }
                ),
                **_runtime_diagnostics(),
            }
        )
        code_tables = [
            {
                "tableIndex": table.index,
                "title": table.title,
                "headers": table.headers,
                "rows": table.records(),
            }
            for table in parsed.tables
            if table.kind == CODE_TABLE
        ]
        samples = [
            {
                "interfaceCode": sample.interface_code,
                "direction": sample.direction,
                "label": sample.label,
                "rawText": sample.raw_text,
                "data": sample.data,
                "fieldNames": sample.field_names,
                "parseError": sample.parse_error,
            }
            for sample in parsed.samples
        ]
        combined = "\n".join(
            [
                *paragraphs,
                *(
                    " | ".join(cell for row in table["rows"] for cell in row)
                    for table in raw_tables
                ),
            ]
        )
        tables = raw_tables
    elif resolved.suffix.lower() in {".md", ".markdown", ".txt"}:
        combined = resolved.read_text(encoding="utf-8")
        line_items = [
            (index, line.strip())
            for index, line in enumerate(combined.splitlines(), start=1)
            if line.strip()
        ]
        paragraphs = [text for _, text in line_items]
        fragments = [
            {
                "fragmentId": f"L{index:06d}",
                "kind": "line",
                "ordinal": index,
                "blockOrdinal": index,
                "sourceLocation": f"文本第 {index} 行",
                "text": text,
            }
            for index, text in line_items
        ]
        tables = []
        field_tables = []
        code_tables = []
        samples = []
        transaction_definitions = []
        xml_samples = []
        diagnostics = {
            "pipeline": "text",
            "paragraphs": len(paragraphs),
            **_runtime_diagnostics(),
        }
    else:
        raise ValueError("任务 4 目前支持 .docx、.md 和 .txt 接口文档")

    redacted_text, redaction_count = redact_secret_literals(combined)
    redacted_paragraphs = []
    for paragraph in paragraphs:
        redacted, count = redact_secret_literals(paragraph)
        redacted_paragraphs.append(redacted)
        redaction_count += count

    def redact_value(value: Any) -> Any:
        nonlocal redaction_count
        if isinstance(value, str):
            redacted, count = redact_secret_literals(value)
            redaction_count += count
            return redacted
        if isinstance(value, list):
            return [redact_value(item) for item in value]
        if isinstance(value, dict):
            return {key: redact_value(item) for key, item in value.items()}
        return value

    _log_parse_diagnostics(resolved, diagnostics)
    return DocumentEvidence(
        source_name=resolved.name,
        source_path=str(resolved),
        text=redacted_text,
        paragraphs=redacted_paragraphs,
        fragments=redact_value(fragments),
        tables=redact_value(tables),
        field_tables=redact_value(field_tables),
        code_tables=redact_value(code_tables),
        samples=redact_value(samples),
        redaction_count=redaction_count,
        transaction_definitions=redact_value(transaction_definitions),
        xml_samples=redact_value(xml_samples),
        markdown=redact_value(markdown),
        table_sidecar=redact_value(table_sidecar),
        reading_blocks=redact_value(reading_blocks),
        diagnostics=diagnostics,
    )
