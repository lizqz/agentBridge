"""Schema-fragment and cross-group validation for nodes 1 and 3."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

from core.llm import LLMResponse, parse_llm_content
from ir.validate_ir import check_crypto_literals, json_path, semantic_errors
from ir_engine.common import DEFAULT_SCHEMA, load_json
from ir_pipeline.document import DocumentEvidence, contains_secret_literal

GROUP_NAMES = {
    "transactions",
    "fieldTables",
    "codeTables",
    "cryptography",
    "communications",
    "generationDecisions",
    "messageEnvelopes",
}

#: 可选分组：文档没有报文头时整体缺省，不影响前五组校验与生成结果。
OPTIONAL_GROUP_NAMES = {"messageEnvelopes"}


def _schema_failure(error: ValidationError) -> str:
    path = json_path(error.absolute_path)
    if (
        error.validator == "required"
        and error.message == "'characterEncoding' is a required property"
    ):
        item_index = next(
            (part for part in reversed(error.absolute_path) if isinstance(part, int)),
            None,
        )
        item_label = (
            f"第 {item_index + 1} 项通讯配置"
            if item_index is not None
            else "通讯配置"
        )
        return (
            f"{item_label}缺少必填字段“字符编码”，"
            "请在“通讯入口”中选择 UTF-8 或 GBK 后保存。"
        )
    return f"{path}: {error.message}"


def _fragment_schema(schema: dict[str, Any], group_name: str) -> dict[str, Any]:
    return {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        **schema["properties"][group_name],
    }


def validate_group(
    group_name: str,
    value: Any,
    schema_path: Path = DEFAULT_SCHEMA,
) -> list[str]:
    if group_name not in GROUP_NAMES:
        raise KeyError(f"未知 IR 分组: {group_name}")
    schema = load_json(schema_path)
    validator = Draft202012Validator(
        _fragment_schema(schema, group_name),
        format_checker=FormatChecker(),
    )
    failures = [_schema_failure(error) for error in validator.iter_errors(value)]
    failures.sort()
    return failures


def _duplicates(values: list[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


def _walk_fields(fields: list[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for field in fields:
        yield field
        yield from _walk_fields(field.get("subFields") or [])


def reference_integrity_errors(partial_ir: dict[str, Any]) -> list[str]:
    """Check transaction-code references without requiring every group to be complete.

    Saving one group must not be blocked by groups that are still being edited,
    so this only rejects states that would break downstream generation:
    duplicate codes, references to unknown codes, and entry-type mismatches.
    """
    transactions = partial_ir.get("transactions")
    if not isinstance(transactions, list):
        return []
    codes = [
        str(item.get("transactionCode") or "")
        for item in transactions
        if isinstance(item, dict)
    ]
    known = {code for code in codes if code}
    failures: list[str] = []
    duplicates = _duplicates([code for code in codes if code])
    if duplicates:
        failures.append("transactions.transactionCode 重复: " + ", ".join(duplicates))

    def unknown(label: str, actual: list[str]) -> None:
        unknown_codes = sorted(set(actual) - known)
        duplicated = _duplicates(actual)
        if unknown_codes:
            failures.append(f"{label} 引用未知交易: {', '.join(unknown_codes)}")
        if duplicated:
            failures.append(f"{label} 重复交易: {', '.join(duplicated)}")

    field_tables = partial_ir.get("fieldTables")
    if isinstance(field_tables, list):
        unknown(
            "fieldTables",
            [
                str(item.get("transactionCode") or "")
                for item in field_tables
                if isinstance(item, dict) and item.get("transactionCode")
            ],
        )

    cryptography = partial_ir.get("cryptography")
    if isinstance(cryptography, dict):
        policies = cryptography.get("policies")
        if isinstance(policies, list):
            unknown(
                "cryptography.policies",
                [
                    str(item.get("transactionCode") or "")
                    for item in policies
                    if isinstance(item, dict) and item.get("transactionCode")
                ],
            )

    communications = partial_ir.get("communications")
    if isinstance(communications, list):
        unknown(
            "communications",
            [
                str(code)
                for item in communications
                if isinstance(item, dict)
                for code in (item.get("transactionCodes") or [])
            ],
        )

    code_tables = partial_ir.get("codeTables")
    if isinstance(code_tables, list):
        for table in code_tables:
            if not isinstance(table, dict):
                continue
            unknown_codes = sorted(
                set(str(code) for code in (table.get("transactionCodes") or []))
                - known
            )
            if unknown_codes:
                failures.append(
                    f"码表 {table.get('codeSetId')} 引用未知交易: "
                    + ", ".join(unknown_codes)
                )

    transaction_by_code = {
        str(item.get("transactionCode")): item
        for item in transactions
        if isinstance(item, dict) and item.get("transactionCode")
    }
    if isinstance(communications, list):
        for communication in communications:
            if not isinstance(communication, dict):
                continue
            for code in communication.get("transactionCodes") or []:
                transaction = transaction_by_code.get(str(code))
                if (
                    transaction
                    and transaction.get("entryType")
                    != communication.get("entryType")
                ):
                    failures.append(f"交易 {code} 的入口类型前后不一致")
    return failures


def validate_predecision_ir(partial_ir: dict[str, Any]) -> list[str]:
    """Validate the official first five groups without inventing decisions."""
    failures: list[str] = []
    for group_name in GROUP_NAMES:
        if group_name == "generationDecisions":
            continue
        if group_name not in partial_ir:
            if group_name not in OPTIONAL_GROUP_NAMES:
                failures.append(f"$.{group_name}: 缺少前置 IR 分组")
            continue
        failures.extend(
            f"$.{group_name}{failure[1:]}" if failure.startswith("$") else failure
            for failure in validate_group(group_name, partial_ir[group_name])
        )
    if failures:
        return failures

    transactions = partial_ir["transactions"]
    transaction_codes = [item["transactionCode"] for item in transactions]
    transaction_set = set(transaction_codes)
    duplicates = _duplicates(transaction_codes)
    if duplicates:
        failures.append("transactions.transactionCode 重复: " + ", ".join(duplicates))

    def exact_coverage(label: str, actual: list[str]) -> None:
        missing = sorted(transaction_set - set(actual))
        unknown = sorted(set(actual) - transaction_set)
        duplicates = _duplicates(actual)
        if missing:
            failures.append(f"{label} 缺少交易: {', '.join(missing)}")
        if unknown:
            failures.append(f"{label} 引用未知交易: {', '.join(unknown)}")
        if duplicates:
            failures.append(f"{label} 重复交易: {', '.join(duplicates)}")

    exact_coverage(
        "fieldTables",
        [item["transactionCode"] for item in partial_ir["fieldTables"]],
    )
    exact_coverage(
        "cryptography.policies",
        [item["transactionCode"] for item in partial_ir["cryptography"]["policies"]],
    )
    exact_coverage(
        "communications",
        [
            transaction_code
            for item in partial_ir["communications"]
            for transaction_code in item["transactionCodes"]
        ],
    )

    transaction_by_code = {
        item["transactionCode"]: item for item in transactions
    }
    for communication in partial_ir["communications"]:
        for transaction_code in communication["transactionCodes"]:
            transaction = transaction_by_code.get(transaction_code)
            if transaction and transaction["entryType"] != communication["entryType"]:
                failures.append(f"交易 {transaction_code} 的入口类型前后不一致")

    dimensions = {item["dimensionName"] for item in partial_ir["codeTables"]}
    code_set_ids = [item["codeSetId"] for item in partial_ir["codeTables"]]
    duplicates = _duplicates(code_set_ids)
    if duplicates:
        failures.append("codeTables.codeSetId 重复: " + ", ".join(duplicates))
    for table in partial_ir["fieldTables"]:
        for field in _walk_fields(
            [*table["requestFields"], *table["responseFields"]]
        ):
            dimension = field.get("codeDimension")
            if dimension and dimension not in dimensions:
                failures.append(
                    f"字段 {table['transactionCode']}.{field['name']} 引用未定义码值维度 {dimension}"
                )
    for code_table in partial_ir["codeTables"]:
        unknown = sorted(set(code_table["transactionCodes"]) - transaction_set)
        if unknown:
            failures.append(
                f"码表 {code_table['codeSetId']} 引用未知交易: {', '.join(unknown)}"
            )

    crypto_errors: list[str] = []
    check_crypto_literals(partial_ir["cryptography"], "$.cryptography", crypto_errors)
    failures.extend(crypto_errors)
    return failures


def validate_complete_ir(ir: dict[str, Any], schema_path: Path = DEFAULT_SCHEMA) -> list[str]:
    schema = load_json(schema_path)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    failures = [_schema_failure(error) for error in validator.iter_errors(ir)]
    failures.sort()
    if not failures:
        failures.extend(semantic_errors(ir))
    return failures


def normalize_for_evidence(value: Any) -> str:
    return re.sub(
        r"[\s（）()：:，,。.;；_/'\"`“”‘’-]+",
        "",
        str(value or ""),
    ).casefold()


PLACEHOLDER_RE = re.compile(
    r"^(?:value|sample|placeholder|tbd|参数值|示例值|待填|x+)$",
    re.IGNORECASE,
)
PLACEHOLDER_LITERALS = {"加密后字符串", "[REDACTED_KEY_VALUE]"}
REQUIRED_VALUES = {"m", "true", "yes", "y", "是", "必填", "required"}


def _json_child_path(path: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    rendered = str(key)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rendered):
        return f"{path}.{rendered}"
    return f"{path}[{json.dumps(rendered, ensure_ascii=False)}]"


def _sample_leaves(value: Any, path: str = "$") -> Iterator[tuple[str, str, Any]]:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = _json_child_path(path, key)
            if isinstance(child, (dict, list)):
                yield from _sample_leaves(child, child_path)
            else:
                yield child_path, str(key), child
    elif isinstance(value, list):
        for index, child in enumerate(value):
            child_path = _json_child_path(path, index)
            if isinstance(child, (dict, list)):
                yield from _sample_leaves(child, child_path)


def _is_placeholder_sample(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    compact = value.strip()
    return compact in PLACEHOLDER_LITERALS or bool(PLACEHOLDER_RE.fullmatch(compact))


def _display_value(value: Any) -> Any:
    if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
        return value
    return str(value)


def _finding(
    code: str,
    transaction_code: str,
    direction: str,
    json_path_value: str,
    declared_value: Any,
    actual_value: Any,
    source_location: Any,
    severity: str,
    status: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "findingId": "",
        "code": code,
        "transactionCode": transaction_code,
        "direction": direction,
        "jsonPath": json_path_value,
        "declaredValue": _display_value(declared_value),
        "actualValue": _display_value(actual_value),
        "sourceLocation": source_location,
        "severity": severity,
        "status": status,
        "message": message,
        **extra,
    }


def _field_location_index(evidence: DocumentEvidence) -> dict[tuple[str, str, str], list[str]]:
    locations: dict[tuple[str, str, str], list[str]] = {}
    for table in evidence.field_tables:
        transaction_code = str(table.get("transactionCode", ""))
        direction = str(table.get("direction", ""))
        table_index = table.get("tableIndex", "?")
        for row_index, row in enumerate(table.get("rows", []), start=2):
            name = normalize_for_evidence(row.get("字段名称", ""))
            if not name:
                continue
            locations.setdefault((transaction_code, direction, name), []).append(
                f"表格 {table_index} 第 {row_index} 行"
            )
    return locations


def _field_declaration_findings(
    partial_ir: dict[str, Any], evidence: DocumentEvidence
) -> list[dict[str, Any]]:
    location_index = _field_location_index(evidence)
    occurrences: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for table_index, table in enumerate(partial_ir.get("fieldTables", []) or []):
        if not isinstance(table, dict):
            continue
        transaction_code = str(table.get("transactionCode", ""))
        for group_name, direction in (
            ("requestFields", "request"),
            ("responseFields", "response"),
        ):
            for field_index, field in enumerate(table.get(group_name, []) or []):
                if not isinstance(field, dict) or not field.get("name"):
                    continue
                name = str(field["name"])
                normalized_name = normalize_for_evidence(name)
                locations = location_index.get(
                    (transaction_code, direction, normalized_name), []
                )
                occurrences.setdefault((transaction_code, normalized_name), []).append(
                    {
                        "name": name,
                        "direction": direction,
                        "documentType": (field.get("type") or {}).get("documentType"),
                        "required": field.get("required"),
                        "jsonPath": (
                            f"$.fieldTables[{table_index}].{group_name}[{field_index}]"
                        ),
                        "sourceLocation": locations[0] if locations else "IR 字段声明",
                    }
                )

    findings: list[dict[str, Any]] = []
    for (transaction_code, _), items in occurrences.items():
        if len(items) < 2:
            continue
        type_values = {
            normalize_for_evidence(item.get("documentType")) for item in items
        }
        required_values = {item.get("required") for item in items}
        conflict_fields = []
        if len(type_values) > 1:
            conflict_fields.append("documentType")
        if len(required_values) > 1:
            conflict_fields.append("required")
        if not conflict_fields:
            continue
        first = items[0]
        findings.append(
            _finding(
                "FIELD_DECLARATION_CONFLICT",
                transaction_code,
                "multiple",
                first["jsonPath"],
                {
                    "documentType": first["documentType"],
                    "required": first["required"],
                },
                [
                    {
                        "direction": item["direction"],
                        "documentType": item["documentType"],
                        "required": item["required"],
                    }
                    for item in items[1:]
                ],
                [item["sourceLocation"] for item in items],
                "ERROR",
                "待处理",
                f"字段 {first['name']} 在不同位置的 {', '.join(conflict_fields)} 声明不一致",
            )
        )
    return findings


def _field_indexes(
    partial_ir: dict[str, Any],
) -> dict[str, dict[str, dict[str, dict[str, Any]]]]:
    result: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for table in partial_ir.get("fieldTables", []) or []:
        if not isinstance(table, dict):
            continue
        transaction_code = str(table.get("transactionCode", ""))
        by_direction = result.setdefault(
            transaction_code, {"request": {}, "response": {}}
        )
        for group_name, direction in (
            ("requestFields", "request"),
            ("responseFields", "response"),
        ):
            for field in table.get(group_name, []) or []:
                if isinstance(field, dict) and field.get("name"):
                    by_direction[direction][str(field["name"]).casefold()] = field
    return result


def _applicable_codes(
    partial_ir: dict[str, Any], transaction_code: str, dimension: str
) -> set[str]:
    candidates = []
    for table in partial_ir.get("codeTables", []) or []:
        if not isinstance(table, dict) or table.get("dimensionName") != dimension:
            continue
        transactions = table.get("transactionCodes", []) or []
        if table.get("scope") != "GLOBAL" and transaction_code not in transactions:
            continue
        candidates.append(table)
    source_tables = [item for item in candidates if item.get("codeSetRole") == "SOURCE"]
    selected = source_tables or candidates
    return {
        str(value.get("code", "")).strip()
        for table in selected
        for value in table.get("values", []) or []
        if isinstance(value, dict) and str(value.get("code", "")).strip()
    }


def _sample_source_location(sample: dict[str, Any], sample_index: int) -> str:
    transaction_code = str(sample.get("interfaceCode", ""))
    direction = str(sample.get("direction", ""))
    label = str(sample.get("label", "文档样例"))
    return f"{transaction_code} {direction} {label} (samples[{sample_index}])"


def validate_protocol_evidence(
    partial_ir: dict[str, Any], evidence: DocumentEvidence
) -> list[dict[str, Any]]:
    """Compare extracted protocol declarations with concrete document examples."""
    findings = _field_declaration_findings(partial_ir, evidence)
    indexes = _field_indexes(partial_ir)
    for sample_index, sample in enumerate(evidence.samples):
        if not isinstance(sample, dict) or sample.get("parseError"):
            continue
        transaction_code = str(sample.get("interfaceCode", ""))
        direction = str(sample.get("direction", ""))
        if direction not in {"request", "response"}:
            continue
        by_direction = indexes.get(transaction_code, {})
        current_fields = by_direction.get(direction, {})
        opposite_direction = "response" if direction == "request" else "request"
        opposite_fields = by_direction.get(opposite_direction, {})
        source_location = _sample_source_location(sample, sample_index)
        for sample_path, field_name, actual_value in _sample_leaves(sample.get("data")):
            normalized_name = field_name.casefold()
            field = current_fields.get(normalized_name)
            if field is None and direction == "request" and normalized_name in opposite_fields:
                findings.append(
                    _finding(
                        "FIELD_DIRECTION_MISMATCH",
                        transaction_code,
                        direction,
                        sample_path,
                        "字段仅在响应字段表中声明",
                        actual_value,
                        source_location,
                        "ERROR",
                        "待处理",
                        f"请求样例包含仅在响应中声明的字段 {field_name}",
                    )
                )
                continue
            if field is None:
                continue

            field_type = field.get("type") or {}
            declared_length = field_type.get("length")
            dimension = field.get("codeDimension")
            validates_value = isinstance(declared_length, int) or bool(dimension)
            if validates_value and _is_placeholder_sample(actual_value):
                findings.append(
                    _finding(
                        "SAMPLE_PLACEHOLDER_UNVERIFIABLE",
                        transaction_code,
                        direction,
                        sample_path,
                        {
                            "length": declared_length,
                            "codeDimension": dimension,
                        },
                        actual_value,
                        source_location,
                        "INFO",
                        "无法验证",
                        f"字段 {field_name} 的样例值是占位文本，已跳过长度和码值校验",
                    )
                )
                continue

            if (
                isinstance(declared_length, int)
                and isinstance(actual_value, str)
                and len(actual_value) > declared_length
            ):
                findings.append(
                    _finding(
                        "FIELD_LENGTH_EXCEEDED",
                        transaction_code,
                        direction,
                        sample_path,
                        declared_length,
                        {"value": actual_value, "length": len(actual_value)},
                        source_location,
                        "ERROR",
                        "待处理",
                        f"字段 {field_name} 的样例长度 {len(actual_value)} 超过声明长度 {declared_length}",
                    )
                )
                # Avoid cascading a malformed-length value into an additional
                # code-table error for the same sample field.
                continue

            if dimension:
                allowed_codes = _applicable_codes(
                    partial_ir, transaction_code, str(dimension)
                )
                rendered_actual = str(actual_value).strip()
                if allowed_codes and rendered_actual not in allowed_codes:
                    findings.append(
                        _finding(
                            "CODE_VALUE_NOT_DECLARED",
                            transaction_code,
                            direction,
                            sample_path,
                            {
                                "codeDimension": dimension,
                                "allowedCodes": sorted(allowed_codes),
                            },
                            actual_value,
                            source_location,
                            "ERROR",
                            "待处理",
                            f"字段 {field_name} 的样例值不在码值维度 {dimension} 中",
                        )
                    )

    for index, finding in enumerate(findings, start=1):
        finding["findingId"] = f"PCF_{index:04d}"
    return findings


SEMANTIC_TOPIC_RE = re.compile(
    r"密钥|秘钥|加密|解密|签名|验签|算法|编码|字符集|通信|连接|报文|长度|超时|"
    r"临时|固定|每次|http|socket|tcp|json|xml|sm[234]",
    re.IGNORECASE,
)


def _semantic_response(value: Any) -> LLMResponse:
    if isinstance(value, LLMResponse):
        return value
    if isinstance(value, str):
        return parse_llm_content(value)
    rendered = json.dumps(value, ensure_ascii=False)
    return LLMResponse(raw_content=rendered, content=rendered, data=value)


def _semantic_json_path(left: str, right: str) -> str:
    combined = f"{left}\n{right}"
    if re.search(r"密钥|秘钥|加密|解密|签名|验签|算法|sm[234]", combined, re.I):
        return "$.cryptography"
    if re.search(r"通信|连接|报文|编码|字符集|http|socket|tcp|json|xml", combined, re.I):
        return "$.communications"
    return "$.fieldTables"


def detect_natural_language_conflicts(
    partial_ir: dict[str, Any],
    evidence: DocumentEvidence,
    llm_callable: Callable[[list[dict[str, str]]], Any],
    *,
    max_attempts: int = 2,
    max_fragments: int = 120,
    max_chars: int = 30000,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return non-blocking, quote-grounded natural-language conflict candidates."""
    selected: list[dict[str, Any]] = []
    char_count = 0
    topic_fragments = [
        item
        for item in evidence.fragments
        if isinstance(item, dict) and SEMANTIC_TOPIC_RE.search(str(item.get("text", "")))
    ]
    truncated = False
    for fragment in topic_fragments:
        text = str(fragment.get("text", ""))
        if len(selected) >= max_fragments or char_count + len(text) > max_chars:
            truncated = True
            break
        selected.append(fragment)
        char_count += len(text)
    if not selected:
        return [], {
            "status": "skipped",
            "attempts": 0,
            "truncated": False,
            "reasonCode": "NO_RELEVANT_NATURAL_LANGUAGE_EVIDENCE",
        }

    fragment_by_id = {str(item["fragmentId"]): item for item in selected}
    previous_errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        messages = [
            {
                "role": "system",
                "content": (
                    "[IR_NARROW_TASK:naturalLanguageContradictions]\n"
                    "你只检查接口协议自然语言中的潜在矛盾。只报告同一主体、"
                    "范围、条件和时点下的直接否定或互斥值；不同交易、请求/响应、"
                    "示例/正式规则、全局/局部或不同条件不算矛盾。不确定时返回空数组。"
                    "引文必须逐字复制指定 fragment 中的文本，不得改写。"
                    "只输出 JSON：{\"contradictions\":[{\"left\":{\"fragmentId\":\"P0001\","
                    "\"quote\":\"原文A\"},\"right\":{\"fragmentId\":\"P0002\",\"quote\":\"原文B\"},"
                    "\"explanation\":\"为什么互斥\"}]}。不得输出其他键或 Markdown。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "fragments": [
                            {
                                "fragmentId": item["fragmentId"],
                                "text": item["text"],
                            }
                            for item in selected
                        ],
                        "previousValidationErrors": previous_errors,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        errors: list[str] = []
        payload: Any = None
        try:
            response = _semantic_response(llm_callable(messages))
            if contains_secret_literal(response.raw_content):
                errors.append("SECRET_LIKE_MODEL_OUTPUT")
            if response.parse_error:
                errors.append("INVALID_JSON_OUTPUT")
            payload = response.data
            if not errors and (
                not isinstance(payload, dict) or set(payload) != {"contradictions"}
            ):
                errors.append("INVALID_TOP_LEVEL_CONTRACT")
            contradictions = payload.get("contradictions") if isinstance(payload, dict) else None
            if not errors and (
                not isinstance(contradictions, list) or len(contradictions) > 20
            ):
                errors.append("INVALID_CONTRADICTIONS_ARRAY")
            if not errors:
                for item in contradictions:
                    if not isinstance(item, dict) or set(item) != {"left", "right", "explanation"}:
                        errors.append("INVALID_CONTRADICTION_ITEM")
                        break
                    if not isinstance(item["explanation"], str) or not 1 <= len(item["explanation"]) <= 300:
                        errors.append("INVALID_EXPLANATION")
                        break
                    for side in ("left", "right"):
                        citation = item[side]
                        if not isinstance(citation, dict) or set(citation) != {"fragmentId", "quote"}:
                            errors.append("INVALID_CITATION")
                            break
                        fragment = fragment_by_id.get(str(citation.get("fragmentId", "")))
                        quote = citation.get("quote")
                        if fragment is None:
                            errors.append("UNKNOWN_FRAGMENT_ID")
                            break
                        if not isinstance(quote, str) or not 4 <= len(quote) <= 500:
                            errors.append("INVALID_QUOTE_LENGTH")
                            break
                        if str(fragment["text"]).count(quote) != 1:
                            errors.append("QUOTE_NOT_EXACT_UNIQUE_SUBSTRING")
                            break
                    if errors:
                        break
                    if item["left"]["fragmentId"] == item["right"]["fragmentId"]:
                        errors.append("CITATIONS_MUST_USE_DISTINCT_FRAGMENTS")
                        break
        except Exception:  # noqa: BLE001 - advisory failure must never block node 1
            errors.append("MODEL_CALL_UNAVAILABLE")

        if errors:
            previous_errors = sorted(set(errors))
            continue

        findings: list[dict[str, Any]] = []
        seen_pairs: set[tuple[tuple[str, str], tuple[str, str]]] = set()
        for item in payload["contradictions"]:
            left = item["left"]
            right = item["right"]
            pair = tuple(
                sorted(
                    (
                        (str(left["fragmentId"]), str(left["quote"])),
                        (str(right["fragmentId"]), str(right["quote"])),
                    )
                )
            )
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            locations = []
            for citation in (left, right):
                fragment = fragment_by_id[str(citation["fragmentId"])]
                quote = str(citation["quote"])
                start = str(fragment["text"]).index(quote)
                locations.append(
                    f"{fragment['sourceLocation']} 字符 {start + 1}-{start + len(quote)}"
                )
            quote_text = f"{left['quote']}\n{right['quote']}"
            matching_transactions = [
                str(transaction.get("transactionCode"))
                for transaction in partial_ir.get("transactions", []) or []
                if transaction.get("transactionCode")
                and str(transaction["transactionCode"]) in quote_text
            ]
            transaction_code = (
                matching_transactions[0]
                if len(set(matching_transactions)) == 1
                else "GLOBAL"
            )
            if "请求" in quote_text and "响应" not in quote_text:
                direction = "request"
            elif "响应" in quote_text and "请求" not in quote_text:
                direction = "response"
            else:
                direction = "general"
            findings.append(
                _finding(
                    "NATURAL_LANGUAGE_CONTRADICTION_CANDIDATE",
                    transaction_code,
                    direction,
                    _semantic_json_path(str(left["quote"]), str(right["quote"])),
                    left["quote"],
                    right["quote"],
                    locations,
                    "WARNING",
                    "候选冲突",
                    str(item["explanation"]),
                    evidenceQuotes=[left, right],
                )
            )
        for index, finding in enumerate(findings, start=1):
            finding["findingId"] = f"NLC_{index:04d}"
        return findings, {
            "status": "completed",
            "attempts": attempt,
            "truncated": truncated,
            "reasonCode": None,
        }

    return [], {
        "status": "unavailable",
        "attempts": max_attempts,
        "truncated": truncated,
        "reasonCode": previous_errors[-1] if previous_errors else "UNKNOWN_FAILURE",
    }
