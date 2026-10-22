"""阶段 ⓪：Normalizer 预处理（纯规则引擎，不调用 LLM）。

在 LLM 提取之前修复文档中的常见格式问题，降低对 LLM 提取质量的依赖。
所有规则只做格式标准化，不做语义推断。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

from ir_pipeline.document import DocumentEvidence


@dataclass(frozen=True)
class NormalizerConfig:
    """规则开关配置，默认全部开启。"""

    normalize_whitespace: bool = True
    normalize_field_case: bool = True
    normalize_code_values: bool = True
    simplify_inline_enums: bool = True
    deduplicate_field_names: bool = True
    merge_continuation_tables: bool = True
    strip_page_headers: bool = True
    normalize_date_format: bool = True
    normalize_decimal_precision: bool = True


@dataclass
class NormalizerReport:
    """规范化报告。"""

    normalizer_version: str = "2.1"
    source_document: str = ""
    rules_applied: list[str] = field(default_factory=list)
    changes: list[dict[str, Any]] = field(default_factory=list)
    unresolved: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "normalizerVersion": self.normalizer_version,
            "sourceDocument": self.source_document,
            "rulesApplied": self.rules_applied,
            "changes": self.changes,
            "unresolved": self.unresolved,
        }


# ---------- 规则实现 ----------

_WHITESPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
# 日期格式 yyyy-MM-dd / yyyy/MM/dd → yyyyMMdd
_DATE_RE = re.compile(
    r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b"
)
# 金额精度：匹配 Decimal(p,s) 中的 s != 2 的情况
_DECIMAL_RE = re.compile(
    r"Decimal\((\d+),\s*(\d+)\)"
)


def _normalize_whitespace(text: str) -> tuple[str, list[dict[str, Any]]]:
    """合并多余空格、统一换行。"""
    changes: list[dict[str, Any]] = []
    original = text
    result = _WHITESPACE_RE.sub(" ", text)
    result = _MULTI_NEWLINE_RE.sub("\n\n", result)
    if result != original:
        changes.append({
            "rule": "NORMALIZE_WHITESPACE",
            "before": original[:80],
            "after": result[:80],
            "count": len(_WHITESPACE_RE.findall(text)),
        })
    return result, changes


def _to_lower_camel(name: str) -> str:
    """将字段名转为 lowerCamelCase。"""
    # 去除前导/尾随下划线
    cleaned = name.strip("_")
    if not cleaned:
        return name
    # 按下划线/空格分割
    parts = re.split(r"[_\s]+", cleaned)
    if len(parts) == 1:
        # 全大写 → 全小写
        if parts[0].isupper() and len(parts[0]) > 1:
            return parts[0].lower()
        # 首字母大写 → 首字母小写
        if parts[0][0].isupper():
            return parts[0][0].lower() + parts[0][1:]
        return parts[0]
    # 多段：首段小写，后续段首字母大写
    result = parts[0].lower()
    for part in parts[1:]:
        if part:
            result += part[0].upper() + part[1:].lower()
    return result


def _normalize_field_names_in_table(
    table: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """对表格中的字段名做 lowerCamel 标准化。"""
    changes: list[dict[str, Any]] = []
    fields = table.get("fields") or table.get("requestFields") or table.get("responseFields")
    if not isinstance(fields, list):
        return table, changes
    new_fields = []
    for field_item in fields:
        if isinstance(field_item, dict) and "name" in field_item:
            original = field_item["name"]
            normalized = _to_lower_camel(original)
            if normalized != original:
                changes.append({
                    "rule": "NORMALIZE_FIELD_CASE",
                    "field": original,
                    "before": original,
                    "after": normalized,
                })
                field_item = {**field_item, "name": normalized}
        new_fields.append(field_item)
    # 写回
    key = "fields" if "fields" in table else ("requestFields" if "requestFields" in table else "responseFields")
    new_table = {**table, key: new_fields}
    return new_table, changes


def _normalize_code_values_in_table(
    table: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """码值统一为两位数字符串（如 '1' → '01'）。"""
    changes: list[dict[str, Any]] = []
    values = table.get("values")
    if not isinstance(values, list):
        return table, changes
    new_values = []
    for item in values:
        if isinstance(item, dict) and "code" in item:
            code = str(item["code"]).strip()
            if code.isdigit() and len(code) == 1:
                padded = f"0{code}"
                changes.append({
                    "rule": "NORMALIZE_CODE_VALUES",
                    "field": code,
                    "before": code,
                    "after": padded,
                })
                item = {**item, "code": padded}
        new_values.append(item)
    return {**table, "values": new_values}, changes


def _simplify_inline_enums_in_field(
    field_item: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """内联枚举转为码表引用：将 field 中的 enumValues 提取为 codeSetId 引用。"""
    changes: list[dict[str, Any]] = []
    enum_values = field_item.get("enumValues")
    if not isinstance(enum_values, list) or not enum_values:
        return field_item, changes
    # 提取为码表引用名
    field_name = field_item.get("name", "unknown")
    code_set_id = f"{field_name}Enum"
    changes.append({
        "rule": "SIMPLIFY_INLINE_ENUMS",
        "field": field_name,
        "before": f"inline enum ({len(enum_values)} values)",
        "after": f"codeSetId={code_set_id}",
    })
    simplified = {**field_item}
    simplified.pop("enumValues", None)
    simplified["codeDimension"] = code_set_id
    return simplified, changes


def _deduplicate_fields(
    fields: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """同名字段去重，保留首次出现。"""
    changes: list[dict[str, Any]] = []
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for field_item in fields:
        name = field_item.get("name", "") if isinstance(field_item, dict) else ""
        if name in seen:
            changes.append({
                "rule": "DEDUPLICATE_FIELD_NAMES",
                "field": name,
                "before": "duplicate",
                "after": "removed",
            })
            continue
        seen.add(name)
        result.append(field_item)
    return result, changes


def _merge_continuation_tables(
    tables: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """跨页表格合并：相同表头+相同 transactionCode 的连续表格合并字段。"""
    changes: list[dict[str, Any]] = []
    if len(tables) < 2:
        return tables, changes
    merged: list[dict[str, Any]] = [tables[0]]
    for table in tables[1:]:
        prev = merged[-1]
        # 判断是否为续表：transactionCode 相同且字段名有重叠
        if (
            prev.get("transactionCode") == table.get("transactionCode")
            and isinstance(prev.get("fields"), list)
            and isinstance(table.get("fields"), list)
        ):
            prev_names = {f.get("name") for f in prev["fields"]}
            new_names = {f.get("name") for f in table["fields"]}
            if prev_names & new_names:
                # 合并：追加新字段
                combined = list(prev["fields"])
                for f in table["fields"]:
                    if f.get("name") not in prev_names:
                        combined.append(f)
                merged[-1] = {**prev, "fields": combined}
                changes.append({
                    "rule": "MERGE_CONTINUATION_TABLES",
                    "field": prev.get("transactionCode", ""),
                    "before": f"{len(prev['fields'])}+{len(table['fields'])} fields",
                    "after": f"{len(combined)} fields",
                })
                continue
        merged.append(table)
    return merged, changes


def _strip_page_headers(
    paragraphs: list[str],
) -> tuple[list[str], list[dict[str, Any]]]:
    """去除页眉页脚：重复出现的短行。"""
    changes: list[dict[str, Any]] = []
    if len(paragraphs) < 4:
        return paragraphs, changes
    # 找出在文中出现 >=3 次的短行（<=30 字符）
    from collections import Counter
    short_lines = [p.strip() for p in paragraphs if len(p.strip()) <= 30 and p.strip()]
    if not short_lines:
        return paragraphs, changes
    counter = Counter(short_lines)
    headers = {line for line, count in counter.items() if count >= 3}
    if not headers:
        return paragraphs, changes
    result = [p for p in paragraphs if p.strip() not in headers]
    changes.append({
        "rule": "STRIP_PAGE_HEADERS",
        "before": f"{len(headers)} header lines",
        "after": f"removed {len(paragraphs) - len(result)} lines",
    })
    return result, changes


def _normalize_dates(text: str) -> tuple[str, list[dict[str, Any]]]:
    """日期格式统一 yyyyMMdd。"""
    changes: list[dict[str, Any]] = []

    def _replace_date(match: re.Match[str]) -> str:
        y, m, d = match.group(1), match.group(2), match.group(3)
        normalized = f"{y}{int(m):02d}{int(d):02d}"
        original = match.group(0)
        if normalized != original:
            changes.append({
                "rule": "NORMALIZE_DATE_FORMAT",
                "before": original,
                "after": normalized,
            })
        return normalized

    result = _DATE_RE.sub(_replace_date, text)
    return result, changes


def _normalize_decimal_precision(
    text: str,
) -> tuple[str, list[dict[str, Any]]]:
    """金额精度统一 Decimal(16,2)。"""
    changes: list[dict[str, Any]] = []

    def _replace_decimal(match: re.Match[str]) -> str:
        precision, scale = match.group(1), match.group(2)
        if scale != "2":
            original = match.group(0)
            normalized = f"Decimal(16,2)"
            changes.append({
                "rule": "NORMALIZE_DECIMAL_PRECISION",
                "before": original,
                "after": normalized,
            })
            return normalized
        return match.group(0)

    result = _DECIMAL_RE.sub(_replace_decimal, text)
    return result, changes


# ---------- 主入口 ----------

def normalize_evidence(
    evidence: DocumentEvidence,
    config: NormalizerConfig = NormalizerConfig(),
) -> tuple[DocumentEvidence, NormalizerReport]:
    """对文档证据执行规范化预处理。

    纯规则引擎，不调用 LLM。所有变更记录在报告中，保留 before/after 便于回溯。
    """
    report = NormalizerReport(source_document=evidence.source_name)
    text = evidence.text
    paragraphs = list(evidence.paragraphs)
    tables = list(evidence.tables)
    field_tables = list(evidence.field_tables)
    code_tables = list(evidence.code_tables)

    # 1. 空白标准化
    if config.normalize_whitespace:
        text, changes = _normalize_whitespace(text)
        report.changes.extend(changes)
        if changes:
            report.rules_applied.append("NORMALIZE_WHITESPACE")

    # 2. 日期格式标准化
    if config.normalize_date_format:
        text, changes = _normalize_dates(text)
        report.changes.extend(changes)
        if changes:
            report.rules_applied.append("NORMALIZE_DATE_FORMAT")

    # 3. 金额精度标准化
    if config.normalize_decimal_precision:
        text, changes = _normalize_decimal_precision(text)
        report.changes.extend(changes)
        if changes:
            report.rules_applied.append("NORMALIZE_DECIMAL_PRECISION")

    # 4. 页眉页脚剥离
    if config.strip_page_headers:
        paragraphs, changes = _strip_page_headers(paragraphs)
        report.changes.extend(changes)
        if changes:
            report.rules_applied.append("STRIP_PAGE_HEADERS")

    # 5. 字段名 lowerCamel 标准化
    if config.normalize_field_case:
        new_field_tables = []
        for ft in field_tables:
            ft, changes = _normalize_field_names_in_table(ft)
            report.changes.extend(changes)
            new_field_tables.append(ft)
        field_tables = new_field_tables
        if any(c["rule"] == "NORMALIZE_FIELD_CASE" for c in report.changes):
            report.rules_applied.append("NORMALIZE_FIELD_CASE")

    # 6. 码值统一两位
    if config.normalize_code_values:
        new_code_tables = []
        for ct in code_tables:
            ct, changes = _normalize_code_values_in_table(ct)
            report.changes.extend(changes)
            new_code_tables.append(ct)
        code_tables = new_code_tables
        if any(c["rule"] == "NORMALIZE_CODE_VALUES" for c in report.changes):
            report.rules_applied.append("NORMALIZE_CODE_VALUES")

    # 7. 内联枚举简化
    if config.simplify_inline_enums:
        new_field_tables = []
        for ft in field_tables:
            if isinstance(ft.get("fields"), list):
                new_fields = []
                for f in ft["fields"]:
                    f, changes = _simplify_inline_enums_in_field(f)
                    report.changes.extend(changes)
                    new_fields.append(f)
                ft = {**ft, "fields": new_fields}
            new_field_tables.append(ft)
        field_tables = new_field_tables
        if any(c["rule"] == "SIMPLIFY_INLINE_ENUMS" for c in report.changes):
            report.rules_applied.append("SIMPLIFY_INLINE_ENUMS")

    # 8. 字段去重
    if config.deduplicate_field_names:
        new_field_tables = []
        for ft in field_tables:
            for key in ("requestFields", "responseFields", "fields"):
                fields = ft.get(key)
                if isinstance(fields, list):
                    deduped, changes = _deduplicate_fields(fields)
                    report.changes.extend(changes)
                    ft = {**ft, key: deduped}
            new_field_tables.append(ft)
        field_tables = new_field_tables
        if any(c["rule"] == "DEDUPLICATE_FIELD_NAMES" for c in report.changes):
            report.rules_applied.append("DEDUPLICATE_FIELD_NAMES")

    # 9. 续表合并
    if config.merge_continuation_tables:
        field_tables, changes = _merge_continuation_tables(field_tables)
        report.changes.extend(changes)
        if changes:
            report.rules_applied.append("MERGE_CONTINUATION_TABLES")

    normalized = replace(
        evidence,
        text=text,
        paragraphs=paragraphs,
        field_tables=field_tables,
        code_tables=code_tables,
    )
    return normalized, report
