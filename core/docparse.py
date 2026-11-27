"""DOCX table recognition and JSON sample extraction."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from docx import Document
from docx.document import Document as DocumentType
from docx.table import Table
from docx.text.paragraph import Paragraph

DocxInput = Union[str, Path, bytes]
FIELD_TABLE = "field_definition"
CODE_TABLE = "code_value"
IRRELEVANT_TABLE = "irrelevant"

FIELD_NAME_HEADER_ALIASES = frozenset(
    {
        "字段名",
        "字段名称",
        "参数",
        "参数名",
        "参数名称",
        "名称",
        "字段",
        "节点属性",
        "元素名",
    }
)
FIELD_TYPE_HEADER_ALIASES = frozenset(
    {"数据类型", "类型", "字段类型", "参数类型"}
)
FIELD_REQUIRED_HEADER_ALIASES = frozenset(
    {
        "是否必须",
        "必须",
        "必填",
        "是否必填",
        "是否必要",
        "是否为必填",
        "必输",
        "是否必输",
    }
)
FIELD_DESCRIPTION_HEADER_ALIASES = frozenset(
    {"中文描述", "中文名称", "字段描述", "参数描述", "参数含义", "含义"}
)
FIELD_NOTE_HEADER_ALIASES = frozenset({"备注", "说明", "示例说明"})

_ZJSZ_TRANSACTION_RE = re.compile(
    r"(?<![A-Za-z0-9])(ZJSZ\d{3})(?![A-Za-z0-9])", re.IGNORECASE
)
_ALPHANUMERIC_TRANSACTION_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]+\d+)(?![A-Za-z0-9])"
)
_NUMERIC_TRANSACTION_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{4,8})(?![A-Za-z0-9])"
)
_TRANSACTION_LABEL_RE = re.compile(
    r"(?:交易|接口|服务)\s*(?:代码|编码|编号|码)\s*[:：]?\s*"
)
_TRAILING_PARENTHESIS_RE = re.compile(r"[（(]\s*([^（）()]*)\s*[）)]\s*[:：]?\s*$")
_SERVICE_VALUE_RE = re.compile(
    r"<\s*(?:service|serviceCode|jydm|jkdm|txCode)\s*>\s*"
    r"([A-Za-z][A-Za-z0-9_.-]{3,31})\s*</",
    re.IGNORECASE,
)
_JSON_SERVICE_VALUE_RE = re.compile(
    r"[\"'](?:service|serviceCode|jydm|jkdm|txCode)[\"']\s*[:=]\s*"
    r"[\"']([A-Za-z][A-Za-z0-9_.-]{3,31})[\"']",
    re.IGNORECASE,
)
_URL_PATH_TOKEN_RE = re.compile(
    r"/([A-Za-z][A-Za-z0-9_.-]{3,31})(?=[/?&\s]|$)"
)
_ENDPOINT_URL_RE = re.compile(
    r"(?:接口地址|请求地址|服务地址|端点地址|地址|url|endpoint)\s*[:：]\s*(\S+)",
    re.IGNORECASE,
)
_NON_CODE_PATH_TOKENS = frozenset(
    {"api", "apis", "rest", "http", "https", "port", "index", "v1", "v2", "v3"}
)

_FIELD_SECTION_KEYWORDS = ("字段", "参数", "请求", "响应", "应答")
_CODE_SECTION_KEYWORDS = (
    "码表",
    "码值",
    "枚举",
    "代码表",
    "编码表",
    "数据字典",
)
_REQUEST_DIRECTION_TERMS = (
    "请求报文体",
    "请求报文头",
    "请求报文",
    "请求内容",
    "请求参数",
    "请求体",
    "入参",
    "输入",
    "request",
)
_RESPONSE_DIRECTION_TERMS = (
    "响应报文体",
    "响应报文头",
    "应答报文体",
    "应答报文头",
    "响应报文",
    "应答报文",
    "应答内容",
    "响应内容",
    "响应参数",
    "响应体",
    "出参",
    "返回",
    "输出",
    "应答",
    "response",
)
_REQUEST_SAMPLE_TERMS = ("请求样例", "请求示例")
_RESPONSE_SAMPLE_TERMS = (
    "应答样例",
    "响应样例",
    "应答示例",
    "响应示例",
    "返回示例",
)
_DIRECTION_LABEL_RE = re.compile(
    r"^(?:输入|输出|请求|响应|应答)\s*"
    r"(?:格式|报文|报文体|报文头|内容|参数|体|样例|示例)\s*$",
    re.IGNORECASE,
)
_DIRECTION_HEADER_ALIASES = frozenset(
    {"项目", "方向", "报文方向", "报文类型", "参数方向"}
)

_FIELD_HEADER_CANONICAL_NAMES = (
    (FIELD_NAME_HEADER_ALIASES, "字段名称"),
    (FIELD_TYPE_HEADER_ALIASES, "数据类型"),
    (FIELD_REQUIRED_HEADER_ALIASES, "是否必须"),
    (FIELD_DESCRIPTION_HEADER_ALIASES, "中文描述"),
    (FIELD_NOTE_HEADER_ALIASES, "备注"),
)


@dataclass(frozen=True)
class ParsedTable:
    index: int
    kind: str
    title: str
    interface_code: Optional[str]
    direction: Optional[str]
    headers: List[str]
    rows: List[List[str]]
    sample_field_names: List[str]
    row_directions: List[Optional[str]]

    @property
    def kind_label(self) -> str:
        return "字段定义表" if self.kind == FIELD_TABLE else "码值表"

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def records(self) -> List[Dict[str, str]]:
        result: List[Dict[str, str]] = []
        for row in self.rows:
            record: Dict[str, str] = {}
            for index, header in enumerate(self.headers):
                value = row[index] if index < len(row) else ""
                if header in record and not _clean_text(value):
                    # A later duplicate column (merged header group) stays empty
                    # for this row; keep the value already contributed.
                    continue
                key = header
                suffix = 2
                while key in record:
                    key = f"{header}#{suffix}"
                    suffix += 1
                record[key] = value
            result.append(record)
        return result


@dataclass(frozen=True)
class JsonSample:
    interface_code: str
    direction: str
    label: str
    raw_text: str
    data: Any
    field_names: List[str]
    parse_error: Optional[str] = None


@dataclass(frozen=True)
class CodeSnippet:
    language: str
    code: str
    context_heading: str
    source_location: str


@dataclass(frozen=True)
class DocumentParseResult:
    source_name: str
    table_count: int
    tables: List[ParsedTable]
    samples: List[JsonSample]
    skipped_table_indices: List[int]
    code_snippets: List[CodeSnippet] = field(default_factory=list)

    @property
    def field_tables(self) -> List[ParsedTable]:
        return [table for table in self.tables if table.kind == FIELD_TABLE]

    @property
    def code_tables(self) -> List[ParsedTable]:
        return [table for table in self.tables if table.kind == CODE_TABLE]

    @property
    def transaction_codes(self) -> List[str]:
        codes: List[str] = []
        for table in self.field_tables:
            if table.interface_code and table.interface_code not in codes:
                codes.append(table.interface_code)
        return codes

    def table_by_index(self, table_index: int) -> ParsedTable:
        for table in self.tables:
            if table.index == table_index:
                return table
        raise ValueError(f"未找到已识别的表格：{table_index}")


def _clean_text(value: str) -> str:
    return " ".join((value or "").replace("\xa0", " ").split())


def _normalized_header_parts(value: str) -> set[str]:
    cleaned = _clean_text(value).casefold()
    parts = {cleaned}
    parts.update(part.strip() for part in re.split(r"[\n/|]", cleaned))
    return {
        re.sub(r"[\s:：()（）\[\]【】_-]+", "", part)
        for part in parts
        if part
    }


def _header_has_alias(value: str, aliases: frozenset[str]) -> bool:
    return bool(_normalized_header_parts(value) & aliases)


def _field_header_score(headers: Sequence[str]) -> int:
    name_hits = sum(
        _header_has_alias(header, FIELD_NAME_HEADER_ALIASES) for header in headers
    )
    type_hits = sum(
        _header_has_alias(header, FIELD_TYPE_HEADER_ALIASES) for header in headers
    )
    required_hits = sum(
        _header_has_alias(header, FIELD_REQUIRED_HEADER_ALIASES)
        for header in headers
    )
    description_hits = sum(
        _header_has_alias(header, FIELD_DESCRIPTION_HEADER_ALIASES)
        for header in headers
    )
    if not name_hits or not (type_hits or required_hits or description_hits):
        return 0
    return (
        name_hits * 4
        + type_hits * 2
        + required_hits * 2
        + description_hits
    )


def _code_header_score(headers: Sequence[str]) -> int:
    if not 2 <= len(headers) <= 4:
        return 0
    normalized = [_clean_text(header) for header in headers]
    has_code = any(
        header != "序号"
        and (
            header == "码"
            or any(marker in header for marker in ("代码", "编码", "编号", "码值"))
        )
        for header in normalized
    )
    has_name = any(
        "名称" in header or "描述" in header or header == "说明"
        for header in normalized
    )
    return 4 if has_code and has_name else 0


def _classification_with_score(headers: Sequence[str]) -> tuple[str, int]:
    normalized = [_clean_text(header) for header in headers]
    joined = "|".join(normalized)
    if any(marker in joined for marker in ("修订", "版本号", "审核人")):
        return IRRELEVANT_TABLE, 0

    field_score = _field_header_score(normalized)
    code_score = _code_header_score(normalized)
    if code_score and not any(
        _header_has_alias(header, FIELD_NAME_HEADER_ALIASES - {"名称"})
        for header in normalized
    ):
        return CODE_TABLE, code_score
    if field_score:
        return FIELD_TABLE, field_score
    if code_score:
        return CODE_TABLE, code_score
    return IRRELEVANT_TABLE, 0


def _read_document(value: DocxInput) -> Tuple[DocumentType, str]:
    if isinstance(value, bytes):
        return Document(BytesIO(value)), "uploaded.docx"
    path = Path(value)
    return Document(path), path.name


def classify_table(headers: Sequence[str]) -> str:
    """Classify a table from its normalized header cells."""
    return _classification_with_score(headers)[0]


def _merged_headers(first: Sequence[str], second: Sequence[str]) -> List[str]:
    merged: List[str] = []
    for index in range(max(len(first), len(second))):
        parts = []
        for row in (first, second):
            value = row[index] if index < len(row) else ""
            if value and value not in parts:
                parts.append(value)
        merged.append(" / ".join(parts))
    return merged


def _canonical_field_headers(headers: Sequence[str]) -> List[str]:
    canonical_headers: List[str] = []
    used: set[str] = set()
    for header in headers:
        if not _clean_text(header):
            # A blank header continues the preceding column group, so its
            # cells belong to the same canonical field.
            canonical_headers.append(
                canonical_headers[-1] if canonical_headers else header
            )
            continue
        canonical = next(
            (
                canonical_name
                for aliases, canonical_name in _FIELD_HEADER_CANONICAL_NAMES
                if _header_has_alias(header, aliases)
                and canonical_name not in used
            ),
            None,
        )
        resolved = canonical or header
        canonical_headers.append(resolved)
        used.add(resolved)
    return canonical_headers


def _canonical_code_headers(headers: Sequence[str]) -> List[str]:
    if any("名称" in header or "描述" in header for header in headers):
        return list(headers)
    canonical_headers = list(headers)
    for index, header in enumerate(canonical_headers):
        if _clean_text(header) == "说明":
            canonical_headers[index] = "名称"
            break
    return canonical_headers


def _is_toc_paragraph(style_name: str, text: str) -> bool:
    normalized_style = style_name.casefold()
    return (
        "toc" in normalized_style
        or "_toc" in text.casefold()
        or "pageref" in text.casefold()
        or "hyperlink" in text.casefold()
    )


def _is_section_heading(paragraph: Paragraph, text: str) -> bool:
    style_name = _clean_text(getattr(paragraph.style, "name", ""))
    if _is_toc_paragraph(style_name, text):
        return False
    normalized_style = style_name.casefold()
    if normalized_style.startswith("heading") or "标题" in style_name:
        return True
    if re.match(r"^\s*\d+(?:\.\d+)+", text) or re.match(
        r"^\s*\d+\s*[、．.]", text
    ):
        return True
    stripped = re.sub(r"^\s*[一二三四五六七八九十]+\s*[、．.]\s*", "", text)
    section_terms = (
        *_FIELD_SECTION_KEYWORDS,
        *_CODE_SECTION_KEYWORDS,
        *_REQUEST_DIRECTION_TERMS,
        *_RESPONSE_DIRECTION_TERMS,
    )
    return stripped.rstrip(":：") in section_terms


def _section_kind(text: str) -> Optional[str]:
    normalized = text.casefold()
    if any(keyword in normalized for keyword in _CODE_SECTION_KEYWORDS):
        return "code"
    if any(keyword in normalized for keyword in _FIELD_SECTION_KEYWORDS) or any(
        term in normalized
        for term in (*_REQUEST_DIRECTION_TERMS, *_RESPONSE_DIRECTION_TERMS)
    ):
        return "field"
    return None


def _direction_from_text(text: str) -> Optional[str]:
    normalized = _clean_text(text).casefold()
    request = any(term in normalized for term in _REQUEST_DIRECTION_TERMS)
    response = any(term in normalized for term in _RESPONSE_DIRECTION_TERMS)
    if request == response:
        return None
    return "request" if request else "response"


def _sample_direction_from_text(text: str) -> Optional[str]:
    if any(term in text for term in _REQUEST_SAMPLE_TERMS):
        return "request"
    if any(term in text for term in _RESPONSE_SAMPLE_TERMS):
        return "response"
    return None


def _unique_transaction_match(pattern: re.Pattern[str], text: str) -> Optional[str]:
    matches = []
    for match in pattern.finditer(text):
        value = match.group(1)
        if pattern is _ALPHANUMERIC_TRANSACTION_RE and not 4 <= len(value) <= 12:
            continue
        normalized = value.upper() if pattern is not _NUMERIC_TRANSACTION_RE else value
        if normalized not in matches:
            matches.append(normalized)
    return matches[0] if len(matches) == 1 else None


def _standard_transaction_code(text: str) -> Optional[str]:
    for pattern in (
        _ZJSZ_TRANSACTION_RE,
        _ALPHANUMERIC_TRANSACTION_RE,
        _NUMERIC_TRANSACTION_RE,
    ):
        matched = _unique_transaction_match(pattern, text)
        if matched:
            return matched
    return None


def _transaction_code_from_text(
    paragraph: Paragraph, text: str, is_heading: bool
) -> Optional[str]:
    style_name = _clean_text(getattr(paragraph.style, "name", ""))
    if _is_toc_paragraph(style_name, text):
        return None
    label = _TRANSACTION_LABEL_RE.search(text)
    if label:
        return _standard_transaction_code(text[label.end() :])
    if is_heading:
        trailing = _TRAILING_PARENTHESIS_RE.search(text)
        if trailing:
            candidate = _standard_transaction_code(trailing.group(1))
            if candidate and (
                not candidate.isdigit() or "交易" in text or "接口" in text
            ):
                return candidate
        legacy = _unique_transaction_match(_ZJSZ_TRANSACTION_RE, text)
        if legacy:
            return legacy
    return None


def _endpoint_code_from_text(text: str) -> Optional[str]:
    """Derive an interface code from a declared endpoint URL's last path token."""
    labeled = _ENDPOINT_URL_RE.search(text)
    if not labeled:
        return None
    url = labeled.group(1)
    if "://" not in url:
        return None
    tokens = _URL_PATH_TOKEN_RE.findall(url)
    if not tokens:
        return None
    candidate = tokens[-1]
    if candidate.casefold() in _NON_CODE_PATH_TOKENS:
        return None
    return candidate


def _document_has_explicit_codes(document: DocumentType) -> bool:
    """Report whether any paragraph declares a transaction code of its own."""
    for paragraph in document.paragraphs:
        text = _clean_text(paragraph.text)
        if text and _transaction_code_from_text(
            paragraph, text, _is_section_heading(paragraph, text)
        ):
            return True
    return False


def _fallback_service_code(document: DocumentType) -> Optional[str]:
    service_values: List[str] = []
    path_tokens: set[str] = set()
    has_interface_heading = False
    for paragraph in document.paragraphs:
        text = _clean_text(paragraph.text)
        if not text:
            continue
        is_heading = _is_section_heading(paragraph, text)
        if _transaction_code_from_text(paragraph, text, is_heading):
            return None
        if is_heading and "接口" in text:
            has_interface_heading = True
        for pattern in (_SERVICE_VALUE_RE, _JSON_SERVICE_VALUE_RE):
            for match in pattern.finditer(text):
                value = match.group(1)
                if value not in service_values:
                    service_values.append(value)
        path_tokens.update(_URL_PATH_TOKEN_RE.findall(text))
    if (
        len(service_values) == 1
        and has_interface_heading
        and service_values[0] in path_tokens
    ):
        return service_values[0]
    return None


def _field_row_directions(
    headers: Sequence[str], rows: Sequence[Sequence[str]], default: Optional[str]
) -> List[Optional[str]]:
    direction_index = next(
        (
            index
            for index, header in enumerate(headers)
            if _normalized_header_parts(header) & _DIRECTION_HEADER_ALIASES
        ),
        None,
    )
    if direction_index is None:
        return [default for _row in rows]
    directions: List[Optional[str]] = []
    active = default
    found_marker = False
    for row in rows:
        marker = row[direction_index] if direction_index < len(row) else ""
        detected = _direction_from_text(marker)
        if detected:
            active = detected
            found_marker = True
        directions.append(active)
    return directions if found_marker else [default for _row in rows]


def _table_values(table: Table) -> Tuple[List[str], List[List[str]]]:
    if not table.rows:
        return [], []
    values = [
        [_clean_text(cell.text) for cell in row.cells] for row in table.rows
    ]
    candidates = [(values[0], 1)]
    if len(values) > 1:
        candidates.extend(
            [
                (values[1], 2),
                (_merged_headers(values[0], values[1]), 2),
            ]
        )
    headers, data_start = max(
        candidates,
        key=lambda candidate: _classification_with_score(candidate[0])[1],
    )
    kind = classify_table(headers)
    if kind == FIELD_TABLE:
        headers = _canonical_field_headers(headers)
    elif kind == CODE_TABLE:
        headers = _canonical_code_headers(headers)
    rows = [row for row in values[data_start:] if any(row)]
    return headers, rows


def _sample_data(text: str) -> Any:
    candidate = text.strip().replace("，", ",").replace("：", ":")
    if "未加密前内容" in candidate:
        start = candidate.find('"DATA"')
        if start < 0:
            raise ValueError("未加密内容中没有 DATA 对象")
        candidate = "{" + candidate[start:] + "}"
    candidate = candidate.replace("……", "").replace("…", "")
    candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
    return json.loads(candidate)


def _field_names(value: Any) -> List[str]:
    names: List[str] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key not in names:
                    names.append(str(key))
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(value)
    return names


def _parse_sample(
    interface_code: Optional[str], direction: Optional[str], label: str, raw_text: str
) -> Optional[JsonSample]:
    if not interface_code or direction not in {"request", "response"}:
        return None
    try:
        data = _sample_data(raw_text)
        return JsonSample(
            interface_code=interface_code,
            direction=direction,
            label=label,
            raw_text=raw_text,
            data=data,
            field_names=_field_names(data),
        )
    except (json.JSONDecodeError, ValueError) as error:
        return JsonSample(
            interface_code=interface_code,
            direction=direction,
            label=label,
            raw_text=raw_text,
            data=None,
            field_names=[],
            parse_error=str(error),
        )


_MONOSPACE_FONT_NAMES = frozenset(
    {
        "consolas",
        "courier new",
        "courier",
        "menlo",
        "monaco",
        "source code pro",
        "jetbrains mono",
        "dejavu sans mono",
    }
)
_CODE_HEADING_KEYWORDS = frozenset(
    {
        "示例代码",
        "代码示例",
        "调用示例",
        "加解密示例",
        "加密示例",
        "解密示例",
        "demo",
        "示例 demo",
        "参考代码",
        "参考实现",
    }
)
_CODE_STYLE_MARKERS = ("code", "代码", "source code")
_CODE_FEATURE_MARKERS = (
    ";",
    "{",
    "}",
    "=",
    "import",
    "def",
    "func",
    "public",
    "class",
    "return",
)
_FENCED_OPEN_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*\s*")
_FENCED_CLOSE_RE = re.compile(r"\s*```\s*$")


def _detect_language(text: str) -> str:
    if any(
        marker in text
        for marker in (
            "import cn.hutool",
            "SM4Utils",
            "public class",
            "package com.",
            "javax.",
        )
    ):
        return "java"
    if "def " in text and any(
        marker in text for marker in ("import", "self", "__init__")
    ):
        return "python"
    if any(
        marker in text for marker in ("require(", "module.exports", "const ")
    ) and "=>" in text:
        return "node"
    if "func " in text and "package main" in text:
        return "go"
    return "unknown"


def _is_monospace_run(paragraph: Paragraph) -> bool:
    runs = [run for run in paragraph.runs if (run.text or "").strip()]
    if not runs:
        return False
    for run in runs:
        font_name = getattr(run.font, "name", None)
        if not font_name or font_name.casefold() not in _MONOSPACE_FONT_NAMES:
            return False
    return True


def _strip_fenced(text: str) -> str:
    result = _FENCED_OPEN_RE.sub("", text, count=1)
    result = _FENCED_CLOSE_RE.sub("", result, count=1)
    return result.strip()


def _is_code_paragraph(
    paragraph: Paragraph, text: str, code_heading_active: bool = False
) -> bool:
    style_name = _clean_text(getattr(paragraph.style, "name", "")).casefold()
    if any(marker in style_name for marker in _CODE_STYLE_MARKERS):
        return True
    if _is_monospace_run(paragraph):
        return True
    if "```" in text:
        return True
    if code_heading_active and any(
        marker in text for marker in _CODE_FEATURE_MARKERS
    ):
        return True
    return False


def parse_docx(value: DocxInput) -> DocumentParseResult:
    """Read a DOCX and retain only recognized field and code-value tables."""
    document, source_name = _read_document(value)
    recognized: List[ParsedTable] = []
    samples: List[JsonSample] = []
    skipped: List[int] = []
    table_index = 0
    current_interface: Optional[str] = None
    current_direction: Optional[str] = None
    current_section = ""
    sample_direction: Optional[str] = None
    sample_lines: Optional[List[str]] = None
    fallback_service_code = _fallback_service_code(document)
    has_explicit_codes = _document_has_explicit_codes(document)
    code_snippets: List[CodeSnippet] = []
    code_buffer: Optional[List[str]] = None
    code_start_index: Optional[int] = None
    code_end_index: Optional[int] = None
    code_heading_active = False
    paragraph_index = -1

    def flush_code_buffer() -> None:
        nonlocal code_buffer, code_start_index, code_end_index
        if not code_buffer:
            code_buffer = None
            code_start_index = None
            code_end_index = None
            return
        joined = "\n".join(code_buffer)
        code_snippets.append(
            CodeSnippet(
                language=_detect_language(joined),
                code=joined,
                context_heading=current_section,
                source_location=f"{source_name}#p{code_start_index}-p{code_end_index}",
            )
        )
        code_buffer = None
        code_start_index = None
        code_end_index = None

    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = _clean_text(block.text)
            if not text:
                continue

            paragraph_index += 1

            if sample_lines is not None:
                flush_code_buffer()
                sample_lines.append(text)
                if text == "}":
                    parsed = _parse_sample(
                        current_interface,
                        sample_direction,
                        "JSON 样例",
                        "\n".join(sample_lines),
                    )
                    if parsed:
                        samples.append(parsed)
                    sample_lines = None
                continue

            is_heading = _is_section_heading(block, text)
            transaction_code = _transaction_code_from_text(block, text, is_heading)
            if not transaction_code and not has_explicit_codes:
                transaction_code = _endpoint_code_from_text(text)
            if transaction_code and transaction_code != current_interface:
                current_interface = transaction_code
                current_direction = None
                sample_direction = None
            elif (
                fallback_service_code
                and current_interface is None
                and is_heading
                and "接口" in text
            ):
                current_interface = fallback_service_code

            if is_heading:
                current_section = text
                code_heading_active = any(
                    keyword in text.casefold() for keyword in _CODE_HEADING_KEYWORDS
                )
                section_kind = _section_kind(text)
                if section_kind == "code":
                    current_direction = None
                    sample_direction = None
                elif section_kind == "field" and not transaction_code:
                    direction = _direction_from_text(text)
                    if direction:
                        current_direction = direction
                        sample_direction = None

            if _DIRECTION_LABEL_RE.match(text):
                detected_direction = _direction_from_text(text)
                if detected_direction:
                    current_direction = detected_direction
                    sample_direction = None

            detected_sample_direction = _sample_direction_from_text(text)
            if detected_sample_direction:
                flush_code_buffer()
                sample_direction = detected_sample_direction
                sample_lines = None
                continue

            if text == "{" and sample_direction:
                flush_code_buffer()
                sample_lines = [text]
                continue

            if "未加密前内容" in text and sample_direction:
                flush_code_buffer()
                parsed = _parse_sample(
                    current_interface, sample_direction, "DATA 明文样例", text
                )
                if parsed:
                    samples.append(parsed)
                continue

            if _is_code_paragraph(block, text, code_heading_active):
                stripped = _strip_fenced(text) if "```" in text else text
                if stripped:
                    if code_buffer is None:
                        code_buffer = []
                        code_start_index = paragraph_index
                    code_buffer.append(stripped)
                    code_end_index = paragraph_index
            else:
                flush_code_buffer()
            continue

        if isinstance(block, Table):
            flush_code_buffer()
            headers, rows = _table_values(block)
            kind = classify_table(headers)
            if kind == IRRELEVANT_TABLE:
                skipped.append(table_index)
                table_index += 1
                continue

            row_directions = (
                _field_row_directions(headers, rows, current_direction)
                if kind == FIELD_TABLE
                else []
            )
            known_directions = {item for item in row_directions if item}
            resolved_direction = (
                next(iter(known_directions))
                if len(known_directions) == 1
                and all(item is not None for item in row_directions)
                else None
            )
            direction_label = {
                "request": "请求内容",
                "response": "应答内容",
            }.get(resolved_direction, "")
            if kind == FIELD_TABLE and current_interface:
                title = f"{current_interface} {direction_label}".strip()
            else:
                title = current_section or f"表格 {table_index}"
            recognized.append(
                ParsedTable(
                    index=table_index,
                    kind=kind,
                    title=title,
                    interface_code=current_interface if kind == FIELD_TABLE else None,
                    direction=resolved_direction if kind == FIELD_TABLE else None,
                    headers=headers,
                    rows=rows,
                    sample_field_names=[],
                    row_directions=row_directions,
                )
            )
            table_index += 1

    flush_code_buffer()

    sample_fields: Dict[Tuple[str, str], List[str]] = {}
    for sample in samples:
        key = (sample.interface_code, sample.direction)
        combined = sample_fields.setdefault(key, [])
        for name in sample.field_names:
            if name not in combined:
                combined.append(name)

    tables = []
    for table in recognized:
        key = (table.interface_code or "", table.direction or "")
        tables.append(
            replace(table, sample_field_names=list(sample_fields.get(key, [])))
        )

    return DocumentParseResult(
        source_name=source_name,
        table_count=len(document.tables),
        tables=tables,
        samples=samples,
        skipped_table_indices=skipped,
        code_snippets=code_snippets,
    )
