"""DOCX table recognition and JSON sample extraction."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from docx import Document
from docx.document import Document as DocumentType
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from .reading_flow import (
    ReadingFlow,
    build_reading_flow,
    iter_document_elements,
)

DocxInput = Union[str, Path, bytes]
HeaderMapper = Callable[
    [Sequence[str], Sequence[Sequence[str]], Optional[Dict[str, str]]],
    Optional[List[str]],
]
FIELD_TABLE = "field_definition"
CODE_TABLE = "code_value"
TRANSACTION_DEFINITION = "transaction_definition"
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
        "元素名称",
        "节点名称",
        "属性名",
        "数据内容",
        "数据项",
        "字段内容",
        "字段标识",
        "英文名",
        "英文名称",
    }
)
FIELD_TYPE_HEADER_ALIASES = frozenset(
    {"数据类型", "类型", "字段类型", "参数类型", "数据格式", "字段格式", "参数格式"}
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
        "是否可为空",
        "是否允许为空",
        "允许为空",
        "可空",
        "非空",
    }
)
FIELD_DESCRIPTION_HEADER_ALIASES = frozenset(
    {
        "中文描述",
        "中文名称",
        "字段描述",
        "参数描述",
        "参数含义",
        "含义",
        "描述",
        "字段说明",
        "参数说明",
        "取值说明",
        "字段中文描述",
    }
)
FIELD_NOTE_HEADER_ALIASES = frozenset(
    {"备注", "说明", "示例说明", "备注说明", "补充说明"}
)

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
    "请求数据",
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
_MESSAGE_HEAD_TERMS = ("报文头", "报头", "消息头", "包头")
_MESSAGE_BODY_TERMS = ("报文体", "消息体", "包体")
_SECTION_NODE_HEADER_ALIASES = frozenset({"节点", "节点名", "报文节点"})
_SECTION_NODE_VALUES = frozenset({"HEAD", "BODY"})
_EXCHANGE_PAIR_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z]{2,16})\s*(?:输出|发送)\s*[，,、/|]?\s*"
    r"([\u4e00-\u9fa5A-Za-z]{2,16})\s*(?:输入|接收)"
)
_REQUEST_SAMPLE_TERMS = ("请求样例", "请求示例")
#: 章节标题前的项目符号（如 “·6.1.1 请求数据包”），不影响编号识别。
_BULLET_PREFIX_RE = re.compile(r"^\s*[·•●▪‣◦]\s*")
#: 纯数字命令字（如 2132）只有出现在交易性质的标题里才算交易码，避免把列表序号当交易。
_NUMERIC_CODE_HEADING_MARKERS = (
    "命令字",
    "指令",
    "通知",
    "请求",
    "应答",
    "响应",
    "申请",
    "查询",
    "获取",
    "确认",
    "撤销",
    "上传",
    "下载",
    "对账",
)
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
    {
        "项目",
        "方向",
        "报文方向",
        "报文类型",
        "参数方向",
        "数据方向",
        "输入输出",
        "请求响应",
        "读写方向",
    }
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
    section: Optional[str] = None
    heading: str = ""
    #: 所属接口的章节标题（如“推送核查申请”），用于交易命名。
    interface_name: str = ""
    #: 接口标识来源（HTTP_ROUTE/SECTION_HEADING/TRANSACTION_CODE）。
    identifier_source: Optional[str] = None
    #: 定长帧结构表的位置（HEAD/BODY/TAIL/TYPE）；普通字段表为 None。
    frame_section: Optional[str] = None
    #: 交易定义表解析出的命令字与请求/应答数据包名；其余表为 None。
    transaction_definition: Optional[Dict[str, str]] = None

    @property
    def kind_label(self) -> str:
        if self.kind == FIELD_TABLE:
            return "字段定义表"
        if self.kind == CODE_TABLE:
            return "码值表"
        if self.kind == TRANSACTION_DEFINITION:
            return "交易定义表"
        return "未识别表"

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
class XmlSample:
    """A message sample captured from paragraph or table text.

    ``raw_text`` 保留完整报文样例，用于按示例还原字段集合、顺序与嵌套结构；
    仅拿到段落片段的旧路径仍然只使用 ``elements`` 对齐大小写。
    """

    interface_code: Optional[str]
    context_heading: str
    root: str
    elements: List[str]
    direction: Optional[str] = None
    raw_text: str = ""


@dataclass(frozen=True)
class DocumentParseResult:
    source_name: str
    table_count: int
    tables: List[ParsedTable]
    samples: List[JsonSample]
    skipped_table_indices: List[int]
    code_snippets: List[CodeSnippet] = field(default_factory=list)
    unrecognized_tables: List[ParsedTable] = field(default_factory=list)
    xml_samples: List[XmlSample] = field(default_factory=list)
    #: 解析计数（只含数量与表头样本，不含正文），用于定位字段在哪一层丢失。
    diagnostics: Dict[str, Any] = field(default_factory=dict)

    @property
    def field_tables(self) -> List[ParsedTable]:
        return [table for table in self.tables if table.kind == FIELD_TABLE]

    @property
    def code_tables(self) -> List[ParsedTable]:
        return [table for table in self.tables if table.kind == CODE_TABLE]

    @property
    def transaction_definitions(self) -> List[ParsedTable]:
        return [
            table
            for table in self.tables
            if table.kind == TRANSACTION_DEFINITION
            and table.transaction_definition
        ]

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


def _is_section_heading(
    paragraph: Paragraph, text: str, number_label: str = ""
) -> bool:
    style_name = _clean_text(getattr(paragraph.style, "name", ""))
    if _is_toc_paragraph(style_name, text):
        return False
    normalized_style = style_name.casefold()
    if normalized_style.startswith("heading") or "标题" in style_name:
        return True
    # 样式名丢失但保留了标题大纲级别（outlineLvl）时仍按标题处理。
    if _paragraph_outline_level(paragraph) > 0:
        return True
    heading_text = _BULLET_PREFIX_RE.sub("", text)
    if re.match(r"^\s*\d+(?:\.\d+)+", heading_text):
        return True
    numbered_item = re.match(r"^\s*\d+\s*[、．.]\s*(.*)$", heading_text, re.DOTALL)
    if numbered_item:
        candidate = numbered_item.group(1).strip()
        if (
            candidate
            and len(candidate) <= 40
            and not re.search(r"\d{6,8}", candidate)
            and not candidate.endswith(("。", "；", ";", "！", "？"))
            and not any(
                marker in candidate for marker in ("回复", "说明：", "注：", "备注：")
            )
        ):
            return True
        return False
    # 正文不含章节号、但段落带“x.y”级自动编号且是短标题时，仍识别为标题；
    # 用于样式名被转换链路改写成 Normal 的文档。
    if number_label:
        candidate = _clean_text(text)
        if (
            re.fullmatch(r"\d+(?:[.．]\d+)+", _clean_text(number_label))
            and candidate
            and len(candidate) <= 40
            and not re.search(r"\d{6,8}", candidate)
            and not candidate.endswith(("。", "；", ";", "！", "？"))
            and not any(
                marker in candidate for marker in ("回复", "说明：", "注：", "备注：")
            )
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


_SAMPLE_FORMAT_TERMS = ("报文格式", "数据格式", "消息格式", "报文示例", "数据示例")


def _sample_direction_from_text(text: str) -> Optional[str]:
    if any(term in text for term in _REQUEST_SAMPLE_TERMS):
        return "request"
    if any(term in text for term in _RESPONSE_SAMPLE_TERMS):
        return "response"
    # “请求报文格式”“响应报文格式”这类标题也直接定义示例方向。
    if any(term in text for term in _SAMPLE_FORMAT_TERMS):
        request = "请求" in text or "输入" in text
        response = "响应" in text or "应答" in text or "返回" in text
        if request != response:
            return "request" if request else "response"
    return None


def _message_section_from_text(text: str) -> Optional[str]:
    """Map a heading to the message part it declares (HEAD/BODY)."""
    normalized = _clean_text(text)
    if any(term in normalized for term in _MESSAGE_HEAD_TERMS):
        return "HEAD"
    if any(term in normalized for term in _MESSAGE_BODY_TERMS):
        return "BODY"
    return None


#: “字节数”类表头说明该表描述的是定长帧布局，而不是 XML 报文头/体字段。
_FRAME_LENGTH_HEADER_ALIASES = frozenset(
    {
        "字节数",
        "字节",
        "字节长度",
        "字节大小",
        "字节数量",
        "bytes",
        "bytelength",
    }
)
_FRAME_SECTION_TERMS = (
    ("TAIL", ("消息尾", "报文尾", "包尾", "帧尾", "messagefoot")),
    ("TYPE", ("消息类型", "报文类型", "帧类型", "messagetype")),
    ("HEAD", (*_MESSAGE_HEAD_TERMS, "帧头")),
    ("BODY", (*_MESSAGE_BODY_TERMS, "帧体")),
)


def _frame_section_from_text(text: str) -> Optional[str]:
    normalized = _clean_text(text).casefold()
    for section, terms in _FRAME_SECTION_TERMS:
        if any(term.casefold() in normalized for term in terms):
            return section
    return None


def _frame_section(headers: Sequence[str], *texts: str) -> Optional[str]:
    """Return the frame part only when the table carries fixed byte widths.

    Interfaces that describe an XML head/body use a 节点 column and semantic
    field types; a 字节数 column is the fingerprint of a byte-level frame
    layout, so those tables must not be treated as message-envelope fields.
    """
    if not any(
        _header_has_alias(header, _FRAME_LENGTH_HEADER_ALIASES) for header in headers
    ):
        return None
    for text in texts:
        section = _frame_section_from_text(text)
        if section:
            return section
    return None



def _section_from_node_column(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> Optional[str]:
    """Read the message part from a 节点 column whose cells are HEAD/BODY."""
    index = next(
        (
            position
            for position, header in enumerate(headers)
            if _normalized_header_parts(header) & _SECTION_NODE_HEADER_ALIASES
        ),
        None,
    )
    if index is None:
        return None
    counts: Dict[str, int] = {}
    for row in rows:
        value = _clean_text(row[index] if index < len(row) else "").upper()
        section = (
            value
            if value in _SECTION_NODE_VALUES
            else _message_section_from_text(value)
        )
        if section:
            counts[section] = counts.get(section, 0) + 1
    if not counts:
        return None
    return max(counts, key=lambda item: counts[item])


def _exchange_parties(text: str) -> Optional[Tuple[str, str]]:
    """Split a "A 输出，B 输入" heading into its two parties."""
    match = _EXCHANGE_PAIR_RE.search(_clean_text(text))
    if not match:
        return None
    return match.group(1), match.group(2)


def _exchange_direction(
    text: str,
    state: Dict[str, Tuple[Tuple[str, str], str]],
    key: str,
) -> Optional[str]:
    """Resolve request/response for exchange headings such as 输出/输入.

    Documents that describe the message from both sides ("结算应用系统输出，
    中心输入" / "中心输出，结算应用系统输入") mention 输入 and 输出 at once, so
    keyword matching alone cannot pick a direction. The first exchange heading in
    a message part is the request; the heading that mirrors its parties is the
    matching response.
    """
    parties = _exchange_parties(text)
    if parties is None:
        return None
    previous = state.get(key)
    if previous is None:
        direction = "request"
    elif previous[0] == (parties[1], parties[0]):
        direction = "response" if previous[1] == "request" else "request"
    elif previous[0] == parties:
        direction = previous[1]
    else:
        direction = "request"
    state[key] = (parties, direction)
    return direction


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


_GENERIC_HEADING_CODE_TOKENS = frozenset(
    {
        "request",
        "response",
        "xml",
        "json",
        "message",
        "head",
        "body",
        "foot",
        "http",
        "https",
    }
)

#: 章节标题出现这些词时，括号里的标识描述的是共享数据包或说明对象，不是交易码。
#: 例如“·5.6.2 一般性请求数据（ReqCodeInfo）”“·5.6.4 对账请求数据（ReqCheck）”。
GENERIC_DEFINITION_MARKERS = (
    "一般性",
    "通用",
    "公共",
    "约定",
    "数据字典",
    "示例",
    "附录",
)


def _single_identifier_code(
    value: str, heading: str = ""
) -> Optional[str]:
    """Accept a single parenthesized identifier heading such as （ReqCheck）."""
    if any(marker in heading for marker in GENERIC_DEFINITION_MARKERS):
        return None
    compact = _clean_text(value)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,31}", compact):
        return None
    if compact.casefold() in _GENERIC_HEADING_CODE_TOKENS:
        return None
    return compact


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
                not candidate.isdigit()
                or "交易" in text
                or "接口" in text
                or any(marker in text for marker in _NUMERIC_CODE_HEADING_MARKERS)
            ):
                return candidate
            single = _single_identifier_code(trailing.group(1), text)
            if single:
                return single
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


def _url_route_code(text: str) -> Optional[str]:
    """Derive a code from a bare endpoint URL (``http://.../bankApi/getToken``).

    Some documents put the URL on its own line under an "接口地址" heading,
    so the label-based ``_endpoint_code_from_text`` never fires.
    """
    for url in _INTERFACE_URL_RE.findall(text):
        tokens = _URL_PATH_TOKEN_RE.findall(url)
        candidate = next(
            (
                token
                for token in reversed(tokens)
                if token.casefold() not in _NON_CODE_PATH_TOKENS
            ),
            None,
        )
        if candidate:
            return candidate
    return None


_HEADING_LEVEL_RE = re.compile(r"(?:heading|标题)\s*(\d+)", re.IGNORECASE)


def _heading_level(paragraph: Paragraph) -> int:
    """Return the outline level of a heading paragraph (0 when unknown)."""
    style_name = _clean_text(getattr(paragraph.style, "name", ""))
    match = _HEADING_LEVEL_RE.search(style_name)
    if match:
        return int(match.group(1))
    return _paragraph_outline_level(paragraph)


def _paragraph_outline_level(
    paragraph: Paragraph, styles: Optional[Dict[str, object]] = None
) -> int:
    """Return the 1-based outline level of a paragraph (0 for body text).

    样式名可能在另存/转换链路里丢失，但 ``outlineLvl`` 仍保留在段落或样式里；
    这里同时读段落与样式（含 basedOn 继承）的大纲级别，用于标题识别与顺序编号。
    """
    style_name = _clean_text(getattr(paragraph.style, "name", ""))
    match = _HEADING_LEVEL_RE.search(style_name)
    if match:
        return int(match.group(1))
    match = re.search(r"标题\s*(\d+)", style_name)
    if match:
        return int(match.group(1))

    def outline_of(ppr: object) -> int:
        if ppr is None:
            return 0
        node = ppr.find(qn("w:outlineLvl"))
        if node is None:
            return 0
        try:
            value = int(node.get(qn("w:val")) or 9)
        except ValueError:
            value = 9
        return value + 1 if value < 9 else 0

    level = outline_of(paragraph._p.pPr)
    if level:
        return level
    element = getattr(getattr(paragraph, "style", None), "element", None)
    seen: set = set()
    while element is not None and id(element) not in seen:
        seen.add(id(element))
        level = outline_of(element.find(qn("w:pPr")))
        if level:
            return level
        based = element.find(qn("w:basedOn"))
        if based is None or not styles:
            break
        element = styles.get(based.get(qn("w:val")) or "")
    return 0


def _style_elements(document: DocumentType) -> Dict[str, object]:
    """Index paragraph styles by ``styleId`` for basedOn chain lookups."""
    try:
        root = document.styles.element
    except Exception:
        return {}
    result: Dict[str, object] = {}
    for style in root.findall(qn("w:style")):
        style_id = style.get(qn("w:styleId"))
        if style_id:
            result[style_id] = style
    return result


def _style_numbering(
    paragraph: Paragraph, styles: Dict[str, object]
) -> Optional[Tuple[str, Optional[str]]]:
    """Resolve automatic numbering declared on the paragraph's style chain.

    Word/WPS 的“多级列表链接到标题样式”只在 styles.xml 里写 ``w:numPr``，
    段落自身没有 ``w:numPr``，只读段落属性会漏掉全部章节号。
    """
    element = getattr(getattr(paragraph, "style", None), "element", None)
    seen: set = set()
    while element is not None and id(element) not in seen:
        seen.add(id(element))
        ppr = element.find(qn("w:pPr"))
        if ppr is not None:
            numpr = ppr.find(qn("w:numPr"))
            if numpr is not None:
                num_id_node = numpr.find(qn("w:numId"))
                ilvl_node = numpr.find(qn("w:ilvl"))
                num_id = (
                    num_id_node.get(qn("w:val"))
                    if num_id_node is not None
                    else None
                )
                if num_id is not None:
                    return num_id, (
                        ilvl_node.get(qn("w:val"))
                        if ilvl_node is not None
                        else None
                    )
        based = element.find(qn("w:basedOn"))
        if based is None:
            break
        element = styles.get(based.get(qn("w:val")) or "")
    return None


#: 章节标题里出现这些词时说明它描述的是报文/规范/流程，而不是具体接口。
_GENERIC_SECTION_NAME_MARKERS = (
    "报文",
    "规范",
    "流程",
    "清单",
    "说明",
    "概述",
    "字典",
    "约束",
    "要求",
)


def _interface_name_from_heading(heading: str) -> str:
    """Keep a chapter title when it names a concrete interface section."""
    name = _clean_text(heading).strip(":： ")
    if not name or len(name) > 40:
        return ""
    if any(marker in name for marker in _GENERIC_SECTION_NAME_MARKERS):
        return ""
    return name


#: 章节标题里出现这些词，说明该小节描述的是接口而不是章节说明或流程要求。
_INTERFACE_HEADING_TERMS = (
    "查询",
    "申请",
    "登记",
    "上传",
    "下载",
    "通知",
    "交易",
    "接口",
    "服务",
    "获取",
    "变更",
    "撤销",
    "注销",
    "对账",
    "同步",
    "推送",
    "签约",
    "解约",
)
_SECTION_HEADING_CODE_RE = re.compile(r"^\s*(\d+)\.(\d+)\s*[.、．]?\s*(\S.*)$")


def section_heading_interface_code(text: str) -> Optional[str]:
    """Derive ``SECTION_x_y`` from an interface heading.

    接口标识的优先级是 显式交易码 > URL 路径 > 章节标题。只有真正的接口小节
    标题（如“4.1. 查询提取人商业贷款信息”）才派生标识，避免把“消息头格式”
    这类章节误当成交易。
    """
    if any(marker in text for marker in GENERIC_DEFINITION_MARKERS):
        return None
    match = _SECTION_HEADING_CODE_RE.match(text)
    if not match:
        return None
    title = match.group(3)
    if not any(term in title for term in _INTERFACE_HEADING_TERMS):
        return None
    return f"SECTION_{match.group(1)}_{match.group(2)}"


_INTERFACE_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


#: 接口小节标题里出现这些词，才认为该标题描述的是可调用接口。
_INTERFACE_SECTION_VERBS = (
    "查询",
    "申请",
    "登记",
    "上传",
    "下载",
    "通知",
    "获取",
    "变更",
    "撤销",
    "注销",
    "对账",
    "同步",
    "推送",
    "签约",
    "解约",
    "反馈",
    "核查",
    "报送",
    "发送",
    "接收",
    "回调",
    "扣款",
    "退款",
    "支付",
    "导入",
    "导出",
    "认证",
    "授权",
)
#: 这些标题即便带章节号，也属于码值/结构/说明章节，不能派生交易标识。
_NON_INTERFACE_SECTION_MARKERS = (
    "接口地址",
    "接口清单",
    "地址",
    "路径",
    "链接",
    "返回码",
    "码值",
    "码表",
    "字典",
    "枚举",
    "清单",
    "流程",
    "说明",
    "规范",
    "约束",
    "要求",
    "结构",
    "格式",
    "示例",
    "概述",
    "附录",
)


def _section_code_from_interface_heading(
    text: str, number_label: str = ""
) -> Optional[str]:
    """Derive a per-interface ``SECTION_*`` code from one heading.

    与整篇级别的判断不同，这里只看当前小节：标题文本里没有编号时，用
    Word 自动编号（numbering.xml）渲染出的编号补位，保证同一份文档里
    只有缺失 URL 的接口退回章节标识，已声明 URL 的接口不受影响。
    """
    title = _clean_text(text)
    if not title:
        return None
    if any(marker in title for marker in _NON_INTERFACE_SECTION_MARKERS):
        return None
    if not any(verb in title for verb in _INTERFACE_SECTION_VERBS):
        return None
    code = section_heading_interface_code(title)
    if code:
        return code
    label = _clean_text(number_label)
    match = re.match(r"^(\d+)[.．](\d+)", label)
    if not match:
        return None
    return f"SECTION_{match.group(1)}_{match.group(2)}"


def _numbering_labels(document: DocumentType) -> Dict[object, str]:
    """Render Word automatic numbering labels for body paragraphs.

    ``paragraph.text`` 不含自动编号，导致“4.1”这类章节号在标题里消失。
    这里按 numbering.xml 的层级定义模拟计数器，返回段落元素到编号文本
    （如 ``3.6``）的映射：优先读段落 ``w:numPr``，其次读样式链上的
    ``w:numPr``（多级列表链接标题样式），最后按标题出现顺序补编号。
    """
    styles = _style_elements(document)
    abstract_levels: Dict[str, Dict[int, Tuple[int, str]]] = {}
    num_to_abstract: Dict[str, str] = {}
    try:
        numbering = document.part.numbering_part.element
    except Exception:  # 没有 numbering.xml 时仍可按标题顺序补编号
        numbering = None
    if numbering is not None:
        for abstract in numbering.findall(qn("w:abstractNum")):
            abstract_id = abstract.get(qn("w:abstractNumId"))
            if abstract_id is None:
                continue
            levels: Dict[int, Tuple[int, str]] = {}
            for level in abstract.findall(qn("w:lvl")):
                ilvl_text = level.get(qn("w:ilvl")) or "0"
                start_node = level.find(qn("w:start"))
                fmt_node = level.find(qn("w:numFmt"))
                text_node = level.find(qn("w:lvlText"))
                start = 1
                if start_node is not None:
                    try:
                        start = int(start_node.get(qn("w:val")) or 1)
                    except ValueError:
                        start = 1
                fmt = fmt_node.get(qn("w:val")) if fmt_node is not None else "decimal"
                lvl_text = text_node.get(qn("w:val")) if text_node is not None else ""
                if fmt in {"bullet", "none"} or not lvl_text:
                    continue
                try:
                    levels[int(ilvl_text)] = (start, lvl_text)
                except ValueError:
                    continue
            abstract_levels[str(abstract_id)] = levels
        for num in numbering.findall(qn("w:num")):
            abstract_node = num.find(qn("w:abstractNumId"))
            if abstract_node is None:
                continue
            num_to_abstract[num.get(qn("w:numId")) or ""] = (
                abstract_node.get(qn("w:val")) or ""
            )
    counters: Dict[str, Dict[int, int]] = {}
    labels: Dict[object, str] = {}
    for paragraph in document.paragraphs:
        ppr = paragraph._p.pPr
        numpr = ppr.find(qn("w:numPr")) if ppr is not None else None
        num_id: Optional[str] = None
        ilvl_raw: Optional[str] = None
        if numpr is not None:
            num_id_node = numpr.find(qn("w:numId"))
            ilvl_node = numpr.find(qn("w:ilvl"))
            num_id = (
                num_id_node.get(qn("w:val")) if num_id_node is not None else None
            )
            ilvl_raw = (
                ilvl_node.get(qn("w:val")) if ilvl_node is not None else None
            )
        if num_id is None:
            resolved = _style_numbering(paragraph, styles)
            if resolved:
                num_id, ilvl_raw = resolved
        if not num_id or num_id == "0":
            continue
        try:
            ilvl = int(ilvl_raw or 0)
        except ValueError:
            ilvl = 0
        abstract_id = num_to_abstract.get(num_id)
        levels = abstract_levels.get(abstract_id or "")
        if not levels or ilvl not in levels:
            continue
        start, lvl_text = levels[ilvl]
        state = counters.setdefault(num_id, {})
        for deeper in [key for key in state if key > ilvl]:
            del state[deeper]
        state[ilvl] = state.get(ilvl, start - 1) + 1

        def render(match: "re.Match[str]") -> str:
            level = int(match.group(1)) - 1
            level_start = levels.get(level, (1, ""))[0]
            return str(state.get(level, level_start))

        labels[paragraph._p] = re.sub(r"%(\d)", render, lvl_text).strip(" .．、")
    _apply_ordinal_heading_labels(document, styles, labels)
    return labels


def _leading_section_number(text: str) -> List[int]:
    """Read a ``4.2.`` style section number from the start of a heading."""
    match = re.match(r"^\s*(\d+(?:[.．]\d+)*)", _clean_text(text))
    if not match:
        return []
    return [int(item) for item in re.findall(r"\d+", match.group(1))]


def _apply_ordinal_heading_labels(
    document: DocumentType,
    styles: Dict[str, object],
    labels: Dict[object, str],
) -> None:
    """Number headings by their position in the outline.

    部分保存/转换链路会把章节号彻底丢掉（只剩标题文字），个别文档只在
    标题样式上挂了自动编号却缺少父级计数。这里统一按标题层级出现顺序
    重算标题编号（第 4 个一级标题下的第 2 个二级标题 → ``4.2``），并用
    正文里已有的 ``4.2``/``4`` 级编号同步计数器，保证不同链路导出的同一
    份文档得到同一套接口标识；非标题段落的自动编号保持原样。
    """
    counters: Dict[int, int] = {}
    for paragraph in document.paragraphs:
        level = _paragraph_outline_level(paragraph, styles)
        if level <= 0:
            continue
        label = labels.pop(paragraph._p, None)
        numbers = _leading_section_number(paragraph.text)
        if numbers:
            for index, value in enumerate(numbers[:level], start=1):
                counters[index] = value
            for deeper in [key for key in counters if key > level]:
                del counters[deeper]
        else:
            counters[level] = counters.get(level, 0) + 1
            for deeper in [key for key in counters if key > level]:
                del counters[deeper]
        if all(index in counters for index in range(1, level + 1)):
            labels[paragraph._p] = ".".join(
                str(counters[index]) for index in range(1, level + 1)
            )
        elif label:
            labels[paragraph._p] = label


#: 裸 URL 段落前允许出现的声明前缀；JSON 样例里的 "fileUrl" 不算接口地址。
_ENDPOINT_URL_PREFIXES = frozenset(
    {
        "",
        "接口",
        "接口地址",
        "地址",
        "请求地址",
        "服务地址",
        "端点地址",
        "url",
        "endpoint",
    }
)


def _is_endpoint_url_text(text: str) -> bool:
    """Report whether a paragraph declares an endpoint rather than quoting a sample URL."""
    if _ENDPOINT_URL_RE.search(text):
        return True
    match = _INTERFACE_URL_RE.search(text)
    if not match:
        return False
    prefix = text[: match.start()].strip(" :：")
    if prefix.casefold() not in _ENDPOINT_URL_PREFIXES:
        return False
    return bool(_URL_PATH_TOKEN_RE.search(text[match.start() :]))


def _headings_with_interface_urls(
    flow: ReadingFlow, numbering_labels: Optional[Dict[object, str]] = None
) -> set:
    """Collect headings whose own section contains an interface URL.

    接口标识优先级是 显式交易码 > URL 路径 > 章节标题，而标题在正文中先于
    URL 出现。若标题先绑定章节标识，随后出现的 URL 就无法生效；这里先按
    小节范围扫一遍，让“本节内有地址”的标题不占章节标识，仍交回 URL。
    """
    labels = numbering_labels or {}
    stack: List[Tuple[int, object]] = []
    marked: set = set()
    for reading_block in flow.blocks:
        block = reading_block.element
        if not isinstance(block, Paragraph):
            continue
        text = _clean_text(block.text)
        if not text:
            continue
        if _is_section_heading(block, text, labels.get(block._p, "")):
            level = _heading_level(block) or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, block._p))
            continue
        if _is_endpoint_url_text(text):
            marked.update(element for _, element in stack)
    return marked


def _document_has_explicit_codes(document: DocumentType) -> bool:
    """Report whether any paragraph declares a transaction code of its own."""
    for element in iter_document_elements(document):
        if not isinstance(element, Paragraph):
            continue
        text = _clean_text(element.text)
        if text and _transaction_code_from_text(
            element, text, _is_section_heading(element, text)
        ):
            return True
    return False


def _fallback_service_code(document: DocumentType) -> Optional[str]:
    service_values: List[str] = []
    path_tokens: set[str] = set()
    has_interface_heading = False
    for element in iter_document_elements(document):
        if not isinstance(element, Paragraph):
            continue
        text = _clean_text(element.text)
        if not text:
            continue
        is_heading = _is_section_heading(element, text)
        if _transaction_code_from_text(element, text, is_heading):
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


_REQUIRED_COLUMN_TOKENS = frozenset(
    {
        "是",
        "否",
        "y",
        "n",
        "yes",
        "no",
        "true",
        "false",
        "必填",
        "非必填",
        "必输",
        "非必输",
        "可选",
        "必须",
        "非必须",
        "m",
        "o",
    }
)
_DESCRIPTION_CELL_MARKERS = (
    "表示",
    "说明",
    "来源",
    "格式",
    "必须",
    "备注",
    "参照",
    "参见",
    "例如",
    "如：",
)
_CONTENT_ROLE_CANONICAL_NAMES = {
    "name": "字段名称",
    "type": "数据类型",
    "required": "是否必须",
    "description": "中文描述",
    "note": "备注",
    "direction": "项目",
}
_TYPE_VALUE_WORDS = frozenset(
    {
        "char",
        "varchar",
        "nvarchar",
        "string",
        "text",
        "c",
        "an",
        "ans",
        "int",
        "integer",
        "long",
        "short",
        "number",
        "numeric",
        "decimal",
        "bigdecimal",
        "amount",
        "double",
        "float",
        "boolean",
        "bool",
        "date",
        "datetime",
        "time",
        "timestamp",
        "binary",
        "blob",
        "clob",
        "object",
        "array",
        "list",
        "map",
        # 中文类型词：文档常直接写“日期/金额/枚举”而不是英文类型名。
        "日期",
        "时间",
        "日期时间",
        "金额",
        "数值",
        "数字",
        "整数",
        "小数",
        "字符串",
        "文本",
        "字符",
        "布尔",
        "枚举",
        "长整型",
        "浮点数",
        "金额类型",
    }
)
_TYPE_VALUE_RE = re.compile(r"([a-z]+)(\(\d+(?:,\d+)?\))?")


def _looks_like_type_value(value: str) -> bool:
    compact = re.sub(r"\s+", "", value).casefold()
    if compact in _TYPE_VALUE_WORDS:
        return True
    match = _TYPE_VALUE_RE.fullmatch(compact)
    return bool(match) and match.group(1) in _TYPE_VALUE_WORDS


def _column_non_empty_values(
    rows: Sequence[Sequence[str]], index: int, limit: int = 40
) -> List[str]:
    values: List[str] = []
    for row in rows[:limit]:
        if index >= len(row):
            continue
        value = _clean_text(row[index])
        if value:
            values.append(value)
    return values


def _is_direction_values(values: Sequence[str]) -> bool:
    if len(values) < 2:
        return False
    known = sum(1 for value in values if _direction_from_text(value))
    return known >= 2 and known * 2 >= len(values)


def _is_type_values(values: Sequence[str]) -> bool:
    if len(values) < 2:
        return False
    known = sum(1 for value in values if _looks_like_type_value(value))
    return known >= 2 and known * 10 >= len(values) * 6


def _is_required_values(values: Sequence[str]) -> bool:
    if len(values) < 2:
        return False
    normalized = {_clean_text(value).casefold() for value in values}
    return bool(normalized) and normalized <= _REQUIRED_COLUMN_TOKENS


def _name_column_score(values: Sequence[str]) -> Optional[Tuple[float, float]]:
    if len(values) < 2:
        return None
    average_length = sum(len(value) for value in values) / len(values)
    unique_ratio = len(set(values)) / len(values)
    if average_length > 40 or unique_ratio < 0.5:
        return None
    if any(len(value) > 80 or "；" in value for value in values):
        return None
    return average_length, unique_ratio


def _looks_like_description_values(values: Sequence[str]) -> bool:
    if not values:
        return False
    hits = sum(
        1
        for value in values
        if len(value) > 40
        or any(marker in value for marker in _DESCRIPTION_CELL_MARKERS)
    )
    return hits * 2 >= len(values)


def _content_field_roles(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> Optional[List[Optional[str]]]:
    if len(headers) < 2 or len(rows) < 2:
        return None
    roles: List[Optional[str]] = [None for _ in headers]
    for index in range(len(headers)):
        values = _column_non_empty_values(rows, index)
        if _is_direction_values(values):
            roles[index] = "direction"
        elif _is_type_values(values):
            roles[index] = "type"
        elif _is_required_values(values):
            roles[index] = "required"
    remaining = [index for index, role in enumerate(roles) if role is None]
    candidates: List[Tuple[int, List[str], Tuple[float, float]]] = []
    for index in remaining:
        values = _column_non_empty_values(rows, index)
        score = _name_column_score(values)
        if score is not None:
            candidates.append((index, values, score))
    if not candidates:
        return None
    name_index, _name_values, (name_average, _name_ratio) = min(
        candidates, key=lambda item: (item[2][0], -item[2][1], item[0])
    )
    roles[name_index] = "name"
    for index, values, _score in candidates:
        if index == name_index:
            continue
        average_length = sum(len(value) for value in values) / len(values)
        if _looks_like_description_values(values) or average_length >= max(
            8, name_average * 1.8
        ):
            roles[index] = "note"
    if "name" not in roles:
        return None
    has_type = "type" in roles
    has_description = "note" in roles
    # 表头字面匹配不可依赖，但只有名称列 + 说明列时容易把两列码值表误判为
    # 字段表；没有类型列时要求至少三列，说明书式的“项目/数据内容/说明”仍可识别。
    if has_type:
        return roles
    if has_description and len(headers) >= 3:
        return roles
    return None


def _content_normalized_headers(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> Optional[List[str]]:
    roles = _content_field_roles(headers, rows)
    if roles is None:
        return None
    normalized: List[str] = []
    used: set[str] = set()
    for index, role in enumerate(roles):
        canonical = _CONTENT_ROLE_CANONICAL_NAMES.get(role) if role else None
        if canonical and canonical not in used:
            normalized.append(canonical)
            used.add(canonical)
        else:
            normalized.append(headers[index])
    return normalized


def parse_table_matrix(
    values: Sequence[Sequence[str]],
    header_mapper: Optional[HeaderMapper] = None,
    context: Optional[Dict[str, str]] = None,
) -> Tuple[List[str], List[List[str]]]:
    """Classify and canonicalize a raw cell matrix.

    Both concrete DOCX tables and text-channel rows (tabs/pipes re-aligned from
    paragraphs) go through this single entry point so header selection and
    semantic inference cannot drift apart.
    """
    if not values:
        return [], []
    matrix = [list(row) for row in values]
    candidates = [(matrix[0], 1)]
    if len(matrix) > 1:
        candidates.extend(
            [
                (matrix[1], 2),
                (_merged_headers(matrix[0], matrix[1]), 2),
            ]
        )
    headers, data_start = max(
        candidates,
        key=lambda candidate: _classification_with_score(candidate[0])[1],
    )
    rows = [row for row in matrix[data_start:] if any(row)]
    if _classification_with_score(headers)[0] == IRRELEVANT_TABLE:
        normalized = _content_normalized_headers(headers, rows)
        if normalized is not None:
            headers = normalized
        elif header_mapper is not None:
            mapped = header_mapper(headers, rows, context)
            if mapped and classify_table(mapped) == FIELD_TABLE:
                headers = list(mapped)
    kind = classify_table(headers)
    if kind == FIELD_TABLE:
        headers = _canonical_field_headers(headers)
        rows = _drop_note_rows(headers, rows)
    elif kind == CODE_TABLE:
        headers = _canonical_code_headers(headers)
    return headers, rows


def _drop_note_rows(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> List[List[str]]:
    """Drop prose note rows that continue a merged cell below a field table.

    e.g. the request-head table ends with a row whose name cell holds
    "Token：是用户登录成功后返回的令牌……" while every other cell is empty.
    Such a row is an annotation, not a field.
    """
    try:
        name_index = headers.index("字段名称")
    except ValueError:
        return [list(row) for row in rows]
    kept: List[List[str]] = []
    for row in rows:
        cells = list(row)
        name = _clean_text(cells[name_index]) if name_index < len(cells) else ""
        others = [
            _clean_text(cell)
            for index, cell in enumerate(cells)
            if index != name_index
        ]
        # Word 会把这个跨列说明行的同一段文字复制到每个单元格。
        if len(name) > 24 and all(cell in {"", name} for cell in others):
            continue
        kept.append(cells)
    return kept


def _table_values(
    table: Table,
    header_mapper: Optional[HeaderMapper] = None,
    context: Optional[Dict[str, str]] = None,
) -> Tuple[List[str], List[List[str]]]:
    if not table.rows:
        return [], []
    values = [
        [_clean_text(cell.text) for cell in row.cells] for row in table.rows
    ]
    return parse_table_matrix(values, header_mapper, context)


_DEFINITION_LABELS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("commandCode", ("命令字", "交易码", "交易代码")),
    ("direction", ("方向",)),
    ("requestPayload", ("请求数据包", "请求包", "请求报文")),
    ("responsePayload", ("应答数据包", "响应数据包", "应答包", "响应包")),
)
_DEFINITION_REQUIRED = ("commandCode", "requestPayload", "responsePayload")


def _raw_table_values(table: Table) -> List[List[str]]:
    return [
        [_clean_text(cell.text) for cell in row.cells] for row in table.rows
    ]


def _transaction_definition(values: Sequence[Sequence[str]]) -> Optional[Dict[str, str]]:
    """Read a key/value table that declares 命令字/方向/请求数据包/应答数据包.

    Such a table is the contract for one command word: the payload element
    names it lists are the XML data-packet roots, which the field tables below
    do not repeat.
    """
    if len(values) < 3 or any(len(row) < 2 for row in values):
        return None
    pairs: Dict[str, str] = {}
    for row in values:
        key = _clean_text(row[0])
        value = _clean_text(row[1])
        if not key or not value:
            continue
        for name, labels in _DEFINITION_LABELS:
            if name in pairs:
                continue
            if any(key.startswith(label) for label in labels):
                pairs[name] = value
                break
    if not all(pairs.get(name) for name in _DEFINITION_REQUIRED):
        return None
    return pairs


def _field_name_column(headers: Sequence[str]) -> Optional[int]:
    for index, header in enumerate(headers):
        if _header_has_alias(header, FIELD_NAME_HEADER_ALIASES):
            return index
    return None


def _continuation_rows(
    previous: Optional[ParsedTable],
    current_section: str,
    current_interface: Optional[str],
    column_count: int,
    rows: Sequence[Sequence[str]],
) -> Optional[List[List[str]]]:
    """Return rows of a continued field table, or ``None`` when unrelated.

    Long field tables are sometimes split by Word into a second table whose
    first row has no header (its leading cells are the tail of the previous
    table), so the header detection sees no field names. Such a table inherits
    the previous header and only keeps rows that carry a field name.
    """
    if previous is None or previous.kind != FIELD_TABLE:
        return None
    if column_count != len(previous.headers):
        return None
    if previous.heading != current_section:
        return None
    if previous.interface_code != current_interface:
        return None
    name_column = _field_name_column(previous.headers)
    if name_column is None:
        return None
    kept = [
        list(row)
        for row in rows
        if name_column < len(row) and _clean_text(row[name_column])
    ]
    return kept or None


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
_XML_LINE_RE = re.compile(r"^\s*<[A-Za-z_][A-Za-z0-9_.\-]*[^>]*>|^\s*</[A-Za-z_]")
_XML_ELEMENT_RE = re.compile(r"<\s*(/?)\s*([A-Za-z_][A-Za-z0-9_.\-]*)")


def _is_xml_sample_line(text: str) -> bool:
    return bool(_XML_LINE_RE.match(text))


def _table_xml_sample_text(
    values: Sequence[Sequence[str]],
) -> Optional[str]:
    """Return the raw XML sample when the whole table is a single sample cell.

    接口文档常把报文样例放进 1x1 表格；这类表格不参与字段表分类，但必须作为
    报文样例保留，否则示例优先的字段结构无从生效。
    """
    cells = [cell.strip() for row in values for cell in row if cell and cell.strip()]
    if len(cells) != 1:
        return None
    text = cells[0]
    if not text.startswith("<") or "</" not in text:
        return None
    if "<field " in text.casefold():
        # <field name="X"> 形式由段落解析路径处理，这里不重复接管。
        return None
    return text


def _xml_sample_from_lines(
    interface_code: Optional[str],
    heading: str,
    lines: List[str],
    *,
    direction: Optional[str] = None,
    raw_text: Optional[str] = None,
) -> Optional[XmlSample]:
    """Build a sample record from contiguous tag-shaped paragraph lines."""
    text = "\n".join(lines)
    root: Optional[str] = None
    elements: List[str] = []
    for match in _XML_ELEMENT_RE.finditer(text):
        if match.group(1):
            continue
        name = match.group(2)
        if name.casefold() == "xml":
            continue
        if root is None:
            root = name
        elif name not in elements:
            elements.append(name)
    if not root:
        return None
    return XmlSample(
        interface_code=interface_code,
        context_heading=heading,
        root=root,
        elements=elements,
        direction=direction,
        raw_text=raw_text if raw_text is not None else text,
    )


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


def parse_docx(
    value: DocxInput,
    *,
    header_mapper: Optional[HeaderMapper] = None,
    document: Optional[DocumentType] = None,
    reading_flow: Optional["ReadingFlow"] = None,
) -> DocumentParseResult:
    """Read a DOCX and retain only recognized field and code-value tables."""
    if document is None:
        document, source_name = _read_document(value)
    else:
        source_name = (
            "uploaded.docx"
            if isinstance(value, bytes)
            else Path(value).name
        )
    flow = reading_flow if reading_flow is not None else build_reading_flow(document)
    recognized: List[ParsedTable] = []
    unrecognized: List[ParsedTable] = []
    samples: List[JsonSample] = []
    skipped: List[int] = []
    table_index = 0
    current_interface: Optional[str] = None
    current_interface_name = ""
    current_interface_source: Optional[str] = None
    current_h1_heading = ""
    current_direction: Optional[str] = None
    current_section = ""
    current_message_section: Optional[str] = None
    exchange_state: Dict[str, Tuple[Tuple[str, str], str]] = {}
    sample_direction: Optional[str] = None
    sample_lines: Optional[List[str]] = None
    sample_depth = 0
    fallback_service_code = _fallback_service_code(document)
    has_explicit_codes = _document_has_explicit_codes(document)
    # 章节标题的自动编号在 paragraph.text 里不可见，先按 numbering.xml 渲染。
    numbering_labels = _numbering_labels(document)
    # 本节内有接口地址的标题不占章节标识，让 URL 继续优先。
    headings_with_urls = _headings_with_interface_urls(flow, numbering_labels)
    code_snippets: List[CodeSnippet] = []
    code_buffer: Optional[List[str]] = None
    code_start_index: Optional[int] = None
    code_end_index: Optional[int] = None
    code_heading_active = False
    paragraph_index = -1
    last_field_table: Optional[ParsedTable] = None
    xml_samples: List[XmlSample] = []
    xml_lines: Optional[List[str]] = None
    sample_label_direction: Optional[str] = None
    reading_table_count = 0
    heading_count = 0
    xml_sample_table_count = 0

    def flush_xml_lines() -> None:
        nonlocal xml_lines
        if xml_lines is None:
            return
        parsed_xml = _xml_sample_from_lines(
            current_interface,
            current_section,
            xml_lines,
            direction=sample_label_direction or current_direction,
        )
        if parsed_xml:
            xml_samples.append(parsed_xml)
        xml_lines = None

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

    for reading_block in flow.blocks:
        block = reading_block.element
        if block is None:
            continue
        if isinstance(block, Paragraph):
            text = _clean_text(block.text)
            if not text:
                continue

            paragraph_index += 1

            # XML 报文示例：连续以 '<' 开头的段落归为一块，仅用于名称大小写。
            if _is_xml_sample_line(text):
                flush_code_buffer()
                if xml_lines is None:
                    xml_lines = []
                xml_lines.append(text)
                continue
            flush_xml_lines()

            if sample_lines is not None:
                flush_code_buffer()
                sample_lines.append(text)
                # 报文示例是嵌套 JSON，不能遇到第一个 '}' 就结束。
                sample_depth += text.count("{") - text.count("}")
                if sample_depth <= 0:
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

            is_heading = _is_section_heading(
                block,
                text,
                numbering_labels.get(getattr(block, "_p", block), ""),
            )
            if is_heading:
                heading_count += 1
            transaction_code = _transaction_code_from_text(block, text, is_heading)
            if not transaction_code and not has_explicit_codes:
                transaction_code = _endpoint_code_from_text(text)
            # 裸 URL 行（“http://IP:PORT/.../getToken”）同样能把本章节绑定到
            # 一个接口；代码取最后一段路径并统一大写，与交易码保持同形。
            # 只认接口地址段落，避免样例报文里的 fileUrl 抢走当前接口。
            route_code = (
                _url_route_code(text)
                if not has_explicit_codes and _is_endpoint_url_text(text)
                else ""
            ) or ""
            route_interface_name = (
                _interface_name_from_heading(current_h1_heading) if route_code else ""
            )
            if route_code and route_interface_name:
                transaction_code = route_code.upper()
            section_code = ""
            if (
                not transaction_code
                and is_heading
                and getattr(block, "_p", block) not in headings_with_urls
            ):
                # 按小节兜底：只有当前接口没有 URL 时才退回章节标识，
                # 不再因为“整篇文中有 URL”就放弃其它接口。
                section_code = _section_code_from_interface_heading(
                    text, numbering_labels.get(getattr(block, "_p", block), "")
                ) or ""
                transaction_code = section_code
            if transaction_code and transaction_code != current_interface:
                current_interface = transaction_code
                if route_code and transaction_code == route_code.upper():
                    current_interface_name = route_interface_name
                    current_interface_source = "HTTP_ROUTE"
                elif section_code:
                    current_interface_name = text
                    current_interface_source = "SECTION_HEADING"
                else:
                    current_interface_name = ""
                    current_interface_source = "TRANSACTION_CODE"
                current_direction = None
                sample_direction = None
                sample_label_direction = None
                exchange_state.clear()
            elif (
                fallback_service_code
                and current_interface is None
                and is_heading
                and "接口" in text
            ):
                current_interface = fallback_service_code

            if is_heading:
                heading_level = _heading_level(block)
                if heading_level == 1:
                    current_h1_heading = text
                    if not transaction_code:
                        # 新的一级章节没有显式接口标识时，不能沿用上一章的 URL 路由。
                        current_interface = None
                        current_interface_name = ""
                        current_interface_source = None
                        current_direction = None
                        sample_direction = None
                current_section = text
                sample_label_direction = None
                code_heading_active = any(
                    keyword in text.casefold() for keyword in _CODE_HEADING_KEYWORDS
                )
                section_kind = _section_kind(text)
                message_section = _message_section_from_text(text)
                if message_section:
                    current_message_section = message_section
                elif section_kind == "code":
                    # 码值表章节不再属于任何报文头/报文体。
                    current_message_section = None
                if section_kind == "code":
                    current_direction = None
                    sample_direction = None
                elif section_kind == "field":
                    direction = _direction_from_text(text)
                    if direction is None and not transaction_code:
                        direction = _exchange_direction(
                            text, exchange_state, current_message_section or ""
                        )
                    if direction:
                        current_direction = direction
                        sample_direction = None

            if _DIRECTION_LABEL_RE.match(text):
                detected_direction = _direction_from_text(text)
                if detected_direction:
                    current_direction = detected_direction
                    sample_label_direction = detected_direction
                    sample_direction = None

            detected_sample_direction = _sample_direction_from_text(text)
            if (
                detected_sample_direction is None
                and current_direction
                and any(term in text for term in ("加密示例", "解密示例"))
            ):
                # “加密/解密示例报文”沿用所在章节的请求/应答方向。
                detected_sample_direction = current_direction
            if detected_sample_direction:
                flush_code_buffer()
                sample_direction = detected_sample_direction
                sample_lines = None
                continue

            if text == "{" and sample_direction:
                flush_code_buffer()
                sample_lines = [text]
                sample_depth = 1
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
            reading_table_count += 1
            flush_code_buffer()
            raw_values = _raw_table_values(block)
            xml_sample_text = _table_xml_sample_text(raw_values)
            if xml_sample_text:
                parsed_sample = _xml_sample_from_lines(
                    current_interface,
                    current_section,
                    [xml_sample_text],
                    direction=sample_label_direction or current_direction,
                    raw_text=xml_sample_text,
                )
                if parsed_sample:
                    xml_samples.append(parsed_sample)
                    skipped.append(table_index)
                    xml_sample_table_count += 1
                    table_index += 1
                    continue
            definition = _transaction_definition(raw_values)
            if definition is not None:
                command_code = definition["commandCode"]
                recognized.append(
                    ParsedTable(
                        index=table_index,
                        kind=TRANSACTION_DEFINITION,
                        title=f"{command_code} 交易定义",
                        interface_code=command_code,
                        direction=None,
                        headers=["项目", "值"],
                        rows=raw_values,
                        sample_field_names=[],
                        row_directions=[],
                        heading=current_section,
                        transaction_definition=definition,
                    )
                )
                last_field_table = None
                table_index += 1
                continue
            headers, rows = _table_values(
                block,
                header_mapper,
                {
                    "title": current_section or f"表格 {table_index}",
                    "heading": current_section,
                },
            )
            kind = classify_table(headers)
            if (
                raw_values
                and classify_table(raw_values[0]) == IRRELEVANT_TABLE
                and last_field_table is not None
                and last_field_table.index == table_index - 1
            ):
                continued = _continuation_rows(
                    last_field_table,
                    current_section,
                    current_interface,
                    len(raw_values[0]),
                    raw_values,
                )
                if continued is not None:
                    headers = list(last_field_table.headers)
                    rows = continued
                    kind = FIELD_TABLE
            if kind == IRRELEVANT_TABLE:
                unrecognized.append(
                    ParsedTable(
                        index=table_index,
                        kind=kind,
                        title=current_section or f"表格 {table_index}",
                        interface_code=None,
                        direction=None,
                        headers=headers,
                        rows=rows,
                        sample_field_names=[],
                        row_directions=[],
                    )
                )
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
            if (
                kind == FIELD_TABLE
                and resolved_direction is None
                and last_field_table is not None
                and last_field_table.heading == current_section
            ):
                # 跨页续写的字段表往往省略方向列，按同一章节上文继承方向，
                # 否则整张续表的字段会被丢弃。
                inherited_direction = last_field_table.direction or next(
                    (
                        item
                        for item in reversed(last_field_table.row_directions)
                        if item
                    ),
                    None,
                )
                if inherited_direction:
                    resolved_direction = inherited_direction
                    if not any(row_directions):
                        row_directions = [
                            inherited_direction for _item in row_directions
                        ]
            direction_label = {
                "request": "请求内容",
                "response": "应答内容",
            }.get(resolved_direction, "")
            if kind == FIELD_TABLE and current_interface:
                # 交易名优先取接口章节标题（“推送核查申请”），路由码/章节码只作标识。
                anchor = current_interface_name
                if not anchor and not current_interface.startswith("SECTION_"):
                    anchor = current_interface
                title = f"{anchor} {direction_label}".strip() or (
                    current_section or f"表格 {table_index}"
                )
            else:
                title = current_section or f"表格 {table_index}"
            table_section: Optional[str] = None
            frame_section: Optional[str] = None
            if kind == FIELD_TABLE:
                frame_section = _frame_section(
                    headers, current_section, title
                )
                if frame_section is None:
                    table_section = (
                        _section_from_node_column(headers, rows)
                        or current_message_section
                    )
            parsed_table = ParsedTable(
                index=table_index,
                kind=kind,
                title=title,
                interface_code=current_interface if kind == FIELD_TABLE else None,
                direction=resolved_direction if kind == FIELD_TABLE else None,
                headers=headers,
                rows=rows,
                sample_field_names=[],
                row_directions=row_directions,
                section=table_section,
                heading=current_section,
                interface_name=current_interface_name if kind == FIELD_TABLE else "",
                identifier_source=(
                    current_interface_source if kind == FIELD_TABLE else None
                ),
                frame_section=frame_section,
            )
            recognized.append(parsed_table)
            last_field_table = parsed_table if kind == FIELD_TABLE else None
            table_index += 1

    flush_code_buffer()
    flush_xml_lines()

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

    field_tables = [table for table in tables if table.kind == FIELD_TABLE]
    diagnostics: Dict[str, Any] = {
        "paragraphs": paragraph_index + 1,
        "headings": heading_count,
        "tableBlocks": reading_table_count,
        "fieldTables": len(field_tables),
        "codeTables": sum(1 for table in tables if table.kind == CODE_TABLE),
        "transactionDefinitionTables": sum(
            1 for table in tables if table.kind == TRANSACTION_DEFINITION
        ),
        "irrelevantTables": len(unrecognized),
        "xmlSampleTables": xml_sample_table_count,
        "fieldTableRows": sum(len(table.rows) for table in field_tables),
        "fieldTablesWithoutCode": sum(
            1 for table in field_tables if not table.interface_code
        ),
        "fieldTablesWithoutDirection": sum(
            1 for table in field_tables if not table.direction
        ),
        "fieldTablesWithoutRows": sum(1 for table in field_tables if not table.rows),
        "fieldTablesSectionDerived": sum(
            1
            for table in field_tables
            if table.identifier_source == "SECTION_HEADING"
        ),
        "fieldTablesHttpRoute": sum(
            1 for table in field_tables if table.identifier_source == "HTTP_ROUTE"
        ),
        "unrecognizedRowCounts": [
            len(table.rows) for table in unrecognized[:10]
        ],
        "unrecognizedHeaders": [
            [_clean_text(cell)[:24] for cell in table.headers[:8]]
            for table in unrecognized[:5]
        ],
    }

    return DocumentParseResult(
        source_name=source_name,
        table_count=reading_table_count,
        tables=tables,
        samples=samples,
        skipped_table_indices=skipped,
        code_snippets=code_snippets,
        unrecognized_tables=unrecognized,
        xml_samples=xml_samples,
        diagnostics=diagnostics,
    )
