"""Prepare source-grounded evidence snippets for guided confirmation fields."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ir_pipeline.document import DocumentEvidence, load_document_evidence
from webapp.guided_confirmation import GUIDED_FIELD_SPECS

NO_EVIDENCE_TEXT = "文档中未找到相关描述"
MAX_EXCERPTS_PER_FIELD = 2
MAX_QUOTE_LENGTH = 420


@dataclass(frozen=True)
class EvidenceExcerpt:
    """One verbatim, redacted quote and its document location."""

    location: str
    quote: str

    def __post_init__(self) -> None:
        if not self.location.strip() or not self.quote.strip():
            raise ValueError("证据原文必须同时包含位置和逐字摘录。")


@dataclass(frozen=True)
class EvidenceBlock:
    """All document clues displayed for one guided confirmation field."""

    group: str
    field_key: str
    excerpts: tuple[EvidenceExcerpt, ...] = ()

    def __post_init__(self) -> None:
        if len(self.excerpts) > MAX_EXCERPTS_PER_FIELD:
            raise ValueError(f"每个待确认字段最多展示 {MAX_EXCERPTS_PER_FIELD} 条证据。")

    @property
    def found(self) -> bool:
        return bool(self.excerpts)

    @property
    def location(self) -> str:
        return self.excerpts[0].location if self.excerpts else ""

    @property
    def quote(self) -> str:
        return self.excerpts[0].quote if self.excerpts else ""

    @property
    def message(self) -> str:
        return "" if self.found else NO_EVIDENCE_TEXT

    def as_dict(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "fieldKey": self.field_key,
            "found": self.found,
            "location": self.location,
            "quote": self.quote,
            "message": self.message,
            "excerpts": [
                {"location": item.location, "quote": item.quote}
                for item in self.excerpts
            ],
        }


@dataclass(frozen=True)
class ConfirmationEvidenceContext:
    """Optional UI selection used to bind excerpts to one confirmation item."""

    transaction_code: str | None = None
    direction: str | None = None
    field_name: str | None = None
    code_set_id: str | None = None

    def __post_init__(self) -> None:
        if self.direction is not None and self.direction.upper() not in {
            "REQUEST",
            "RESPONSE",
        }:
            raise ValueError("direction 只能是 REQUEST 或 RESPONSE。")


@dataclass(frozen=True)
class _Candidate:
    location: str
    text: str
    order: int


@dataclass(frozen=True)
class _Rule:
    any_patterns: tuple[str, ...]
    required_pattern_groups: tuple[tuple[str, ...], ...] = ()
    excluded_patterns: tuple[str, ...] = ()


def _rule(
    *any_patterns: str,
    required: tuple[tuple[str, ...], ...] = (),
    excluded: tuple[str, ...] = (),
) -> _Rule:
    return _Rule(any_patterns, required, excluded)


_TOPIC_RULES: dict[str, _Rule] = {
    "transaction_scope": _rule(
        r"交易(?:代码|码|编号|名称)",
        r"接口(?:代码|编号|名称)",
    ),
    "entry_transport": _rule(
        r"(?<![A-Za-z0-9_])https?(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])socket(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])tcp(?![A-Za-z0-9_])",
        r"专线",
        r"(?:网络|通信|通讯|连接|调用|请求)方式",
        r"网络(?:连接|通信|通讯|采用)",
    ),
    "field_identity": _rule(r"字段名称?", r"参数名称?", r"字段名", r"参数名"),
    "field_direction": _rule(r"请求", r"响应", r"应答", r"返回参数", r"入参", r"出参"),
    "field_type": _rule(
        r"数据类型",
        r"字段类型",
        r"(?<![A-Za-z0-9_])char\s*\(",
        r"(?<![A-Za-z0-9_])(?:string|integer|decimal|date|datetime|boolean|binary)(?![A-Za-z0-9_])",
    ),
    "field_required": _rule(r"是否必填", r"必填", r"可选", r"(?<![A-Za-z0-9_])required(?![A-Za-z0-9_])", r"(?<![A-Za-z0-9_])M(?![A-Za-z0-9_])"),
    "field_length": _rule(r"长度", r"最大位数", r"(?<![A-Za-z0-9_])char\s*\(\s*\d+\s*\)"),
    "field_precision": _rule(r"精度", r"有效数字", r"总位数", r"(?<![A-Za-z0-9_])precision(?![A-Za-z0-9_])"),
    "field_scale": _rule(r"小数位", r"小数点后", r"(?<![A-Za-z0-9_])scale(?![A-Za-z0-9_])", r"(?<![A-Za-z0-9_])decimal\s*\("),
    "field_item": _rule(r"数组", r"列表", r"集合", r"明细项", r"(?<![A-Za-z0-9_])array(?![A-Za-z0-9_])"),
    "field_note": _rule(r"备注", r"补充说明", r"注意事项", r"约束"),
    "field_format": _rule(r"日期格式", r"时间格式", r"格式要求", r"yyyy", r"HH:mm"),
    "empty_field_table": _rule(r"无字段", r"字段为空", r"暂无字段", r"暂未定义字段"),
    "code_table": _rule(
        r"码值表",
        r"代码表",
        r"编码表",
        r"数据字典",
        r"码值维度",
        r"参(?:照|见)表",
    ),
    "code_role": _rule(r"原始码值", r"目标码值", r"码值转换", r"代码转换", r"映射关系"),
    "code_scope": _rule(r"全部交易", r"所有交易", r"适用交易", r"仅.*交易", r"全局码表", r"通用码表"),
    "code_values": _rule(
        r"码值",
        r"代码.*含义",
        r"编码\s*[|｜].*名称",
        r"代码\s*[|｜].*名称",
        r".+\s+[|｜]\s+.+",
    ),
    "crypto_switch": _rule(r"加密开关", r"是否加密", r"启用加密", r"关闭加密", r"加密配置"),
    "crypto_scheme": _rule(r"(?<![A-Za-z0-9_])SM2(?![A-Za-z0-9_])", r"(?<![A-Za-z0-9_])SM4(?![A-Za-z0-9_])", r"国密", r"数字信封", r"临时(?:密钥|秘钥)", r"加密方法"),
    "crypto_mode": _rule(r"(?<![A-Za-z0-9_])ECB(?![A-Za-z0-9_])", r"(?<![A-Za-z0-9_])CBC(?![A-Za-z0-9_])", r"(?<![A-Za-z0-9_])GCM(?![A-Za-z0-9_])", r"分组模式", r"encryptEcb", r"decryptEcb"),
    "ciphertext_encoding": _rule(
        r"(?<![A-Za-z0-9_])BASE64(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])HEX(?![A-Za-z0-9_])",
        r"十六进制",
        r"密文(?:编码|表示|字符串)",
        required=((r"密文", r"加密后", r"cipher", r"encrypt"),),
        excluded=(r"附件", r"PDF文件", r"证明文件", r"协议文件"),
    ),
    "key_reference_type": _rule(
        r"(?:密钥|秘钥)管理",
        r"(?:密钥|秘钥)别名",
        r"key\s*alias",
        r"配置中心",
        r"环境变量",
        r"密钥服务",
    ),
    "peer_public_key": _rule(r"对端公钥", r"公钥"),
    "self_private_key": _rule(r"本方私钥", r"私钥"),
    "static_symmetric_key": _rule(
        r"静态.*(?:SM4|对称).*(?:密钥|秘钥)",
        r"固定.*(?:SM4|对称).*(?:密钥|秘钥)",
        r"预(?:置|共享).*(?:SM4|对称).*(?:密钥|秘钥)",
        required=(
            (r"静态", r"固定", r"预置", r"预共享"),
            (r"(?<![A-Za-z0-9_])SM4(?![A-Za-z0-9_])", r"对称"),
            (r"密钥", r"秘钥"),
        ),
        excluded=(r"临时", r"会话", r"公钥", r"私钥"),
    ),
    "session_key": _rule(r"临时(?:密钥|秘钥)", r"会话密钥", r"随机(?:密钥|秘钥)", r"session\s*key"),
    "deployment": _rule(r"部署配置", r"待配置", r"部署时", r"环境变量", r"配置中心", r"占位"),
    "message_format": _rule(r"(?<![A-Za-z0-9_])JSON(?![A-Za-z0-9_])", r"(?<![A-Za-z0-9_])XML(?![A-Za-z0-9_])", r"报文格式", r"消息格式", r"正文格式"),
    # Generic Chinese "编码" is intentionally excluded: it commonly means a bank
    # or business code, not a character set.
    "character_encoding": _rule(
        r"(?<![A-Za-z0-9_])UTF-?8(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])GBK(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])GB2312(?![A-Za-z0-9_])",
        r"字符集",
        r"字符编码",
        r"(?<![A-Za-z0-9_])charset(?![A-Za-z0-9_])",
    ),
    "routing": _rule(
        r"路由",
        r"分发",
        r"处理器",
        r"根据.*交易码",
        r"交易码.*(?:识别|区分|选择)",
        r"(?<![A-Za-z0-9_])JYDM(?![A-Za-z0-9_]).*交易代码",
        r"交易代码.*(?<![A-Za-z0-9_])JYDM(?![A-Za-z0-9_])",
    ),
    "endpoint": _rule(
        r"(?<![A-Za-z0-9_])URL(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])URI(?![A-Za-z0-9_])",
        r"接口地址",
        r"访问路径",
        r"端点",
        r"(?<![A-Za-z0-9_])endpoint(?![A-Za-z0-9_])",
        r"https?://",
        r"地址待定",
        r"(?:生产|测试).*地址.*待定",
    ),
    "content_type": _rule(
        r"content\s*-?\s*type",
        r"application/(?:json|xml)",
        r"text/xml",
        r"接口参数.*(?<![A-Za-z0-9_])(?:json|xml)(?![A-Za-z0-9_]).*格式",
        r"报文.*(?<![A-Za-z0-9_])(?:json|xml)(?![A-Za-z0-9_])",
    ),
    "framing": _rule(r"粘包", r"拆包", r"报文边界", r"分帧", r"长度头", r"分隔符", r"固定长度报文"),
    "transaction_code_field": _rule(
        r"交易码字段",
        r"交易代码字段",
        r"接口代码字段",
        r"报文.*交易码",
        r"(?<![A-Za-z0-9_])JYDM(?![A-Za-z0-9_]).*交易代码",
        r"交易代码.*(?<![A-Za-z0-9_])JYDM(?![A-Za-z0-9_])",
    ),
    "length_header": _rule(r"长度头", r"长度前缀", r"报文长度字段", r"前\s*[248]\s*字节.*长度"),
    "delimiter": _rule(r"分隔符", r"终止符", r"结束符"),
    "fixed_length": _rule(r"固定长度", r"定长报文", r"每条报文.*\d+\s*字节"),
}


_FIELD_TOPICS: dict[str, dict[str, str]] = {
    "transactions": {
        "selectedTransactions": "transaction_scope",
        "entryType": "entry_transport",
    },
    "fieldTables": {
        "transactionCode": "transaction_scope",
        "direction": "field_direction",
        "fieldName": "field_identity",
        "description": "field_note",
        "documentType": "field_type",
        "targetType": "field_type",
        "required": "field_required",
        "length": "field_length",
        "precision": "field_precision",
        "scale": "field_scale",
        "itemType": "field_item",
        "note": "field_note",
        "codeDimension": "code_table",
        "formatHint": "field_format",
        "createEmptyTable": "empty_field_table",
    },
    "codeTables": {
        "selectedTable": "code_table",
        "codeSetId": "code_table",
        "dimensionName": "code_table",
        "dimensionDescription": "code_table",
        "codeSetRole": "code_role",
        "scope": "code_scope",
        "selectedTransactions": "transaction_scope",
        "values": "code_values",
    },
    "cryptography": {
        "selectedTransactions": "transaction_scope",
        "globalReferenceType": "crypto_switch",
        "globalReferenceName": "crypto_switch",
        "schemeId": "crypto_scheme",
        "enabledReferenceType": "crypto_switch",
        "enabledReferenceName": "crypto_switch",
        "mode": "crypto_mode",
        "ciphertextEncoding": "ciphertext_encoding",
        "keyReferenceType": "key_reference_type",
        "peerPublicKeyName": "peer_public_key",
        "selfPrivateKeyName": "self_private_key",
        "staticSymmetricKeyName": "static_symmetric_key",
        "sessionKeyLength": "session_key",
        "useDeploymentPlaceholders": "deployment",
    },
    "communications": {
        "selectedTransactions": "transaction_scope",
        "entryType": "entry_transport",
        "messageFormat": "message_format",
        "characterEncoding": "character_encoding",
        "routingStrategy": "routing",
        "endpointTemplate": "endpoint",
        "contentType": "content_type",
        "framing": "framing",
        "transactionCodeField": "transaction_code_field",
        "lengthHeaderBytes": "length_header",
        "delimiter": "delimiter",
        "fixedLengthBytes": "fixed_length",
    },
}


def build_confirmation_evidence(
    document_path: str | Path,
    partial_ir: dict[str, Any] | None = None,
    pending: list[dict[str, Any]] | None = None,
    *,
    context: ConfirmationEvidenceContext | None = None,
) -> dict[str, dict[str, EvidenceBlock]]:
    """Build an evidence block for every registered guided confirmation field."""

    evidence = load_document_evidence(Path(document_path))
    partial_ir = partial_ir or {}
    context = context or ConfirmationEvidenceContext()
    candidates = _document_candidates(evidence)
    group_candidates = {
        "fieldTables": _field_table_candidates(evidence, context),
        "codeTables": _code_table_candidates(evidence, partial_ir, context),
    }
    dynamic_patterns = _dynamic_patterns(partial_ir, context)
    # Pending reasons explain why confirmation is needed, but they are not source
    # quotations and must never enter the evidence candidate collection.
    _ = pending

    result: dict[str, dict[str, EvidenceBlock]] = {}
    for group, specs in GUIDED_FIELD_SPECS.items():
        group_topics = _FIELD_TOPICS[group]
        result[group] = {}
        for field_key in specs:
            rule = _TOPIC_RULES[group_topics[field_key]]
            excerpts = _matching_excerpts(
                group_candidates.get(group, candidates),
                rule,
                dynamic_patterns.get((group, field_key), ()),
            )
            result[group][field_key] = EvidenceBlock(
                group=group,
                field_key=field_key,
                excerpts=excerpts,
            )
    return result


def render_confirmation_evidence_group(
    group: str,
    evidence_map: dict[str, dict[str, EvidenceBlock]],
) -> str:
    """Render one group's field-by-field source clues as safe Markdown."""

    if group not in GUIDED_FIELD_SPECS:
        raise ValueError(f"不支持引导式确认分组：{group!r}。")
    blocks = evidence_map.get(group)
    if not isinstance(blocks, dict):
        raise TypeError(f"证据映射缺少分组：{group}。")

    expected = set(GUIDED_FIELD_SPECS[group])
    if set(blocks) != expected:
        raise ValueError(f"{group} 分组的证据字段与引导字段不一致。")

    lines = [
        "### 节点①找到的文档线索",
        "",
        "以下是节点①读取到的相关原文。线索可能不足以直接定值，因此仍需人工确认。",
    ]
    for field_key, spec in GUIDED_FIELD_SPECS[group].items():
        block = blocks[field_key]
        lines.extend(["", f"#### {spec.question}", ""])
        if not block.found:
            lines.append(f"**{NO_EVIDENCE_TEXT}**")
            continue
        for excerpt in block.excerpts:
            location = html.escape(excerpt.location, quote=True)
            quote = html.escape(excerpt.quote, quote=False).replace("\n", " ")
            lines.extend(
                [
                    f"<p><strong>位置：</strong><code>{location}</code></p>",
                    f"<pre><code>{quote}</code></pre>",
                ]
            )
    return "\n".join(lines)


def unique_explicit_evidence_value(
    block: EvidenceBlock,
    value_patterns: dict[str, tuple[str, ...]],
) -> tuple[str, EvidenceExcerpt] | None:
    """Return a value only when source excerpts explicitly support one value.

    EvidenceBlock.found only means that related text exists.  It is not enough
    to skip human confirmation.  This helper deliberately requires literal,
    field-specific patterns and rejects excerpts which mention conflicting
    values.
    """

    matches: dict[str, EvidenceExcerpt] = {}
    for excerpt in block.excerpts:
        for value, patterns in value_patterns.items():
            if any(re.search(pattern, excerpt.quote, re.IGNORECASE) for pattern in patterns):
                matches.setdefault(value, excerpt)
    if len(matches) != 1:
        return None
    return next(iter(matches.items()))


def _document_candidates(evidence: DocumentEvidence) -> tuple[_Candidate, ...]:
    candidates: list[_Candidate] = []
    order = 0
    for fragment in evidence.fragments:
        if not isinstance(fragment, dict):
            continue
        location = str(fragment.get("sourceLocation", "")).strip()
        text = str(fragment.get("text", "")).strip()
        if location and text:
            candidates.append(_Candidate(location, text, order))
            order += 1

    for table_position, table in enumerate(evidence.tables, start=1):
        if not isinstance(table, dict):
            continue
        table_index = table.get("index")
        display_index = table_index + 1 if isinstance(table_index, int) else table_position
        rows = table.get("rows", [])
        if not isinstance(rows, list):
            continue
        for row_index, row in enumerate(rows, start=1):
            if not isinstance(row, list):
                continue
            text = " | ".join(str(cell).strip() for cell in row if str(cell).strip())
            if text:
                candidates.append(
                    _Candidate(
                        f"DOCX 表格 {display_index} 第 {row_index} 行",
                        text,
                        order,
                    )
                )
                order += 1
    return tuple(candidates)


def _field_table_candidates(
    evidence: DocumentEvidence,
    context: ConfirmationEvidenceContext,
) -> tuple[_Candidate, ...]:
    """Return only rows from the field tables selected by the current UI context."""

    transaction_code = (context.transaction_code or "").strip().casefold()
    direction = (context.direction or "").strip().casefold()
    field_name = _normalized_field_name(context.field_name)
    candidates: list[_Candidate] = []
    for table in evidence.field_tables:
        if not isinstance(table, dict):
            continue
        if transaction_code and (
            str(table.get("transactionCode", "")).strip().casefold()
            != transaction_code
        ):
            continue
        if direction and str(table.get("direction", "")).strip().casefold() != direction:
            continue
        table_index = table.get("tableIndex")
        if not isinstance(table_index, int):
            continue
        raw_table = _raw_table(evidence, table_index)
        if raw_table is None:
            continue
        field_column = _field_name_column(table)
        for row_index, row in enumerate(raw_table.get("rows", []), start=1):
            if not isinstance(row, list):
                continue
            if field_name:
                if field_column is None or field_column >= len(row):
                    continue
                if _normalized_field_name(row[field_column]) != field_name:
                    continue
            text = _row_text(row)
            if text:
                candidates.append(
                    _Candidate(
                        f"DOCX 表格 {table_index + 1} 第 {row_index} 行",
                        text,
                        len(candidates),
                    )
                )
    return tuple(candidates)


def _code_table_candidates(
    evidence: DocumentEvidence,
    partial_ir: dict[str, Any],
    context: ConfirmationEvidenceContext,
) -> tuple[_Candidate, ...]:
    """Return only source rows belonging to the selected parsed code table."""

    selected_indexes = _selected_code_table_indexes(evidence, partial_ir, context)
    candidates: list[_Candidate] = []
    for table in evidence.code_tables:
        if not isinstance(table, dict):
            continue
        table_index = table.get("tableIndex")
        if not isinstance(table_index, int) or table_index not in selected_indexes:
            continue
        title = str(table.get("title", "")).strip()
        title_candidate = _source_title_candidate(evidence, title, len(candidates))
        if title_candidate is not None:
            candidates.append(title_candidate)
        raw_table = _raw_table(evidence, table_index)
        if raw_table is None:
            continue
        for row_index, row in enumerate(raw_table.get("rows", []), start=1):
            if not isinstance(row, list):
                continue
            text = _row_text(row)
            if text:
                candidates.append(
                    _Candidate(
                        f"DOCX 表格 {table_index + 1} 第 {row_index} 行",
                        text,
                        len(candidates),
                    )
                )
    return tuple(candidates)


def _selected_code_table_indexes(
    evidence: DocumentEvidence,
    partial_ir: dict[str, Any],
    context: ConfirmationEvidenceContext,
) -> set[int]:
    all_indexes = {
        table["tableIndex"]
        for table in evidence.code_tables
        if isinstance(table, dict) and isinstance(table.get("tableIndex"), int)
    }
    selected_id = (context.code_set_id or "").strip()
    if not selected_id:
        return all_indexes

    selected_ir = next(
        (
            item
            for item in partial_ir.get("codeTables", [])
            if isinstance(item, dict) and item.get("codeSetId") == selected_id
        ),
        {},
    )
    description = _normalized_text(selected_ir.get("dimensionDescription"))
    section_match = re.search(r"(\d+)_(\d+)$", selected_id)
    section = (
        f"{section_match.group(1)}.{section_match.group(2)}"
        if section_match
        else ""
    )
    matched = {
        table["tableIndex"]
        for table in evidence.code_tables
        if isinstance(table, dict)
        and isinstance(table.get("tableIndex"), int)
        and (
            (description and description in _normalized_text(table.get("title")))
            or (section and section in str(table.get("title", "")))
        )
    }
    return matched


def _source_title_candidate(
    evidence: DocumentEvidence, title: str, order: int
) -> _Candidate | None:
    normalized_title = _normalized_text(title)
    if not normalized_title:
        return None
    for fragment in reversed(evidence.fragments):
        if not isinstance(fragment, dict):
            continue
        text = str(fragment.get("text", "")).strip()
        location = str(fragment.get("sourceLocation", "")).strip()
        if location and normalized_title in _normalized_text(text):
            return _Candidate(location, text, order)
    return None


def _raw_table(evidence: DocumentEvidence, table_index: int) -> dict[str, Any] | None:
    return next(
        (
            table
            for table in evidence.tables
            if isinstance(table, dict) and table.get("index") == table_index
        ),
        None,
    )


def _field_name_column(table: dict[str, Any]) -> int | None:
    for index, header in enumerate(table.get("headers", [])):
        if str(header).strip() in {"字段名称", "参数名称", "字段名", "参数名"}:
            return index
    return None


def _normalized_field_name(value: Any) -> str:
    return re.sub(r"^[.…·]+", "", str(value or "").strip()).casefold()


def _normalized_text(value: Any) -> str:
    return "".join(str(value or "").split()).casefold()


def _row_text(row: list[Any]) -> str:
    return " | ".join(str(cell).strip() for cell in row if str(cell).strip())


def _matching_excerpts(
    candidates: tuple[_Candidate, ...],
    rule: _Rule,
    dynamic_patterns: tuple[str, ...],
) -> tuple[EvidenceExcerpt, ...]:
    ranked: list[tuple[int, int, _Candidate, re.Match[str]]] = []
    patterns = (*dynamic_patterns, *rule.any_patterns)
    for candidate in candidates:
        if any(re.search(pattern, candidate.text, re.IGNORECASE) for pattern in rule.excluded_patterns):
            continue
        if any(
            not any(re.search(pattern, candidate.text, re.IGNORECASE) for pattern in group)
            for group in rule.required_pattern_groups
        ):
            continue
        matches = [
            re.search(pattern, candidate.text, re.IGNORECASE) for pattern in patterns
        ]
        found = [match for match in matches if match is not None]
        if not found:
            continue
        dynamic_hits = sum(match is not None for match in matches[: len(dynamic_patterns)])
        semantic_hits = len(found) - dynamic_hits
        short_heading_penalty = 120 if len(candidate.text) < 10 else 0
        score = dynamic_hits * 300 + semantic_hits * 100 - short_heading_penalty
        ranked.append((score, -candidate.order, candidate, found[0]))

    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    excerpts: list[EvidenceExcerpt] = []
    seen_quotes: set[str] = set()
    for _score, _order, candidate, match in ranked:
        quote = _verbatim_excerpt(candidate.text, match)
        if quote in seen_quotes:
            continue
        excerpts.append(EvidenceExcerpt(candidate.location, quote))
        seen_quotes.add(quote)
        if len(excerpts) == MAX_EXCERPTS_PER_FIELD:
            break
    return tuple(excerpts)


def _verbatim_excerpt(text: str, match: re.Match[str]) -> str:
    if len(text) <= MAX_QUOTE_LENGTH:
        return text
    half_context = (MAX_QUOTE_LENGTH - len(match.group(0))) // 2
    start = max(0, match.start() - half_context)
    end = min(len(text), match.end() + half_context)
    if end - start < MAX_QUOTE_LENGTH:
        start = max(0, end - MAX_QUOTE_LENGTH)
        end = min(len(text), start + MAX_QUOTE_LENGTH)
    return text[start:end].strip()


def _dynamic_patterns(
    partial_ir: dict[str, Any],
    context: ConfirmationEvidenceContext,
) -> dict[tuple[str, str], tuple[str, ...]]:
    transaction_terms: list[str] = []
    for item in partial_ir.get("transactions", []):
        if isinstance(item, dict):
            if context.transaction_code and (
                str(item.get("transactionCode", "")).strip()
                != context.transaction_code.strip()
            ):
                continue
            transaction_terms.extend(
                str(item.get(key, "")).strip()
                for key in ("transactionCode", "transactionName")
            )
    transaction_patterns = _literal_patterns(transaction_terms)

    result: dict[tuple[str, str], tuple[str, ...]] = {}
    result[("fieldTables", "transactionCode")] = transaction_patterns

    field_patterns = _literal_patterns([context.field_name or ""])
    if field_patterns:
        for field_key in GUIDED_FIELD_SPECS["fieldTables"]:
            if field_key != "createEmptyTable":
                result[("fieldTables", field_key)] = field_patterns

    selected_code_table = next(
        (
            item
            for item in partial_ir.get("codeTables", [])
            if isinstance(item, dict)
            and item.get("codeSetId") == context.code_set_id
        ),
        {},
    )
    code_patterns = _literal_patterns(
        [str(selected_code_table.get("dimensionDescription", ""))]
    )
    if code_patterns:
        for field_key in (
            "selectedTable",
            "codeSetId",
            "dimensionName",
            "dimensionDescription",
        ):
            result[("codeTables", field_key)] = code_patterns
    return result


def _literal_patterns(values: list[str]) -> tuple[str, ...]:
    result: list[str] = []
    for value in values:
        if len(value) < 3:
            continue
        escaped = re.escape(value)
        if value.isascii() and value.replace("_", "").isalnum():
            escaped = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])"
        if escaped not in result:
            result.append(escaped)
    return tuple(result)


def _validate_registry() -> None:
    if set(_FIELD_TOPICS) != set(GUIDED_FIELD_SPECS):
        raise RuntimeError("证据主题分组未覆盖全部引导式确认分组。")
    for group, specs in GUIDED_FIELD_SPECS.items():
        topics = _FIELD_TOPICS[group]
        if set(topics) != set(specs):
            raise RuntimeError(f"证据主题未覆盖 {group} 的全部引导式确认字段。")
        unknown_topics = set(topics.values()) - set(_TOPIC_RULES)
        if unknown_topics:
            raise RuntimeError(f"{group} 使用了未知证据主题：{sorted(unknown_topics)}")


_validate_registry()
