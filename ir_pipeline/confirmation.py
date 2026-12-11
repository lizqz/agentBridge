"""Human-confirmation helpers for the first five IR groups."""

from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ir_engine.common import write_text
from ir_pipeline.http_paths import semantic_endpoint_path
from ir_pipeline.validation import validate_group, validate_predecision_ir

LOGGER = logging.getLogger(__name__)

PREDECISION_GROUPS = (
    "transactions",
    "fieldTables",
    "codeTables",
    "cryptography",
    "communications",
)

#: 可选分组：仅在文档声明了公共报文头时出现，确认页原样保留。
OPTIONAL_PREDECISION_GROUPS = ("messageEnvelopes",)

_TARGET_TYPES = {
    "STRING",
    "INTEGER",
    "LONG",
    "DECIMAL",
    "BOOLEAN",
    "DATE",
    "DATETIME",
    "OBJECT",
    "ARRAY",
    "BINARY",
}
_ITEM_TYPES = {"STRING", "INTEGER", "LONG", "DECIMAL", "BOOLEAN", "OBJECT"}
_TRANSACTION_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


class ConfirmationError(ValueError):
    """Raised when human-confirmation input cannot form a valid partial IR."""


class ConfirmationValidationError(ConfirmationError):
    """Raised when edited content violates the official pre-decision contract."""

    def __init__(self, failures: list[str]):
        super().__init__("人工确认 IR 校验失败:\n- " + "\n- ".join(failures))
        self.failures = failures


def _load_json_source(source: Path | str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(source, Mapping):
        value = copy.deepcopy(dict(source))
    else:
        try:
            if isinstance(source, str) and source.lstrip().startswith(("{", "[")):
                value = json.loads(source)
            else:
                value = json.loads(Path(source).resolve().read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ConfirmationError(f"提取产物不是合法 JSON: {error}") from error
    if not isinstance(value, dict):
        raise ConfirmationError("提取产物顶层必须是 JSON 对象")
    return value


def load_confirmation_artifact(
    source: Path | str | Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load a node-1 artifact or a direct first-five-group IR."""
    artifact = _load_json_source(source)
    if "partialIr" in artifact:
        partial_ir = artifact.get("partialIr")
        pending = artifact.get("pendingConfirmations", [])
    else:
        partial_ir = artifact
        pending = []
    if not isinstance(partial_ir, dict):
        raise ConfirmationError("提取产物缺少 partialIr 对象")
    if not isinstance(pending, list) or not all(
        isinstance(item, dict) for item in pending
    ):
        raise ConfirmationError("pendingConfirmations 必须是对象数组")
    missing = [name for name in PREDECISION_GROUPS if name not in partial_ir]
    if missing:
        raise ConfirmationError("前五组 IR 缺少: " + ", ".join(missing))
    unknown = sorted(
        set(partial_ir)
        - {"irVersion", *PREDECISION_GROUPS, *OPTIONAL_PREDECISION_GROUPS}
    )
    if unknown:
        raise ConfirmationError("前置 IR 包含未约定分组: " + ", ".join(unknown))
    return copy.deepcopy(partial_ir), copy.deepcopy(pending)


def render_group(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def pending_rows(pending: list[dict[str, Any]]) -> list[list[Any]]:
    return [
        [
            index,
            item.get("path", "$"),
            item.get("taskId", ""),
            (
                "等待自动校验"
                if item.get("taskId") == "crossGroupValidation"
                else item.get("status", "待人工确认")
            ),
            item.get("reason", ""),
            item.get("attempts", 0),
        ]
        for index, item in enumerate(pending)
    ]


def pending_choices(pending: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [
        (
            f"{index} | {item.get('path', '$')} | {item.get('taskId', '')}",
            str(index),
        )
        for index, item in enumerate(pending)
        if item.get("taskId") != "crossGroupValidation"
    ]


def actionable_pending(pending: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        copy.deepcopy(item)
        for item in pending
        if item.get("taskId") != "crossGroupValidation"
    ]


def _pending_group(item: dict[str, Any]) -> str:
    return str(item.get("taskId", "")).split(":", 1)[0]


def _cross_pending(reason: str) -> dict[str, Any]:
    return {
        "path": "$",
        "taskId": "crossGroupValidation",
        "status": "等待自动校验",
        "reason": reason,
        "attempts": 0,
    }


def _group_from_cross_error(error: str) -> str:
    for group_name in PREDECISION_GROUPS:
        if error.startswith((f"$.{group_name}", group_name)):
            return group_name
    if "入口类型前后不一致" in error:
        return "communications"
    if "字段" in error and "码值维度" in error:
        return "fieldTables"
    if "码表" in error:
        return "codeTables"
    return "communications"


def prune_stale_pending(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Drop ``group:transactionCode`` items whose transaction code is gone.

    Renaming or deleting a transaction rewrites the IR but cannot rewrite task
    ids captured during extraction. Keeping them would make ``canContinue``
    false forever because the frontend can no longer locate a matching
    transaction.
    """
    transactions = partial_ir.get("transactions")
    if not isinstance(transactions, list):
        return copy.deepcopy(pending)
    known = {
        str(item.get("transactionCode") or "")
        for item in transactions
        if isinstance(item, dict) and item.get("transactionCode")
    }
    retained: list[dict[str, Any]] = []
    dropped: list[str] = []
    for item in pending:
        task_id = str(item.get("taskId", ""))
        group, separator, code = task_id.partition(":")
        if (
            separator
            and code
            and group in PREDECISION_GROUPS
            and code not in known
        ):
            dropped.append(task_id)
            continue
        retained.append(copy.deepcopy(item))
    if dropped:
        LOGGER.info(
            "已清理失效待确认项 count=%d taskIds=%s",
            len(dropped),
            dropped,
        )
    return retained


def reconcile_pending_confirmations(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Refresh the automatic cross-group item without asking for a JSON patch."""
    actionable = actionable_pending(prune_stale_pending(partial_ir, pending))
    cross_errors = validate_predecision_ir(partial_ir)
    if not cross_errors:
        return actionable
    if not actionable:
        for group_name in dict.fromkeys(
            _group_from_cross_error(error) for error in cross_errors
        ):
            actionable.append(
                {
                    "path": f"$.{group_name}",
                    "taskId": group_name,
                    "status": "待人工确认",
                    "reason": "; ".join(cross_errors),
                    "attempts": 0,
                }
            )
    return [
        *actionable,
        _cross_pending("等待其他确认项完成；页面会在每次应用后自动重新执行跨组校验"),
    ]


def finalize_pending_group(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    task_id: str,
) -> list[dict[str, Any]]:
    """Remove a valid form item and automatically refresh cross-group validation."""
    group_name = task_id.split(":", 1)[0]
    if group_name not in PREDECISION_GROUPS:
        raise ConfirmationError(f"不支持人工填写的待确认类型: {task_id}")
    group_errors = validate_group(group_name, partial_ir.get(group_name))
    remaining: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []
    for item in pending:
        if item.get("taskId") == "crossGroupValidation":
            continue
        current_task = str(item.get("taskId", ""))
        same_task = current_task == task_id
        same_group = ":" not in task_id and _pending_group(item) == group_name
        if same_task or same_group:
            matched.append(copy.deepcopy(item))
        else:
            remaining.append(copy.deepcopy(item))

    if group_errors:
        reason = "; ".join(group_errors)
        for item in matched or [
            {
                "path": f"$.{group_name}",
                "taskId": task_id,
                "status": "待人工确认",
                "attempts": 0,
            }
        ]:
            item["reason"] = reason
            remaining.append(item)
        return reconcile_pending_confirmations(partial_ir, remaining)

    cross_errors = validate_predecision_ir(partial_ir)
    if not remaining and cross_errors:
        item = (matched or [{}])[0]
        item.update(
            {
                "path": item.get("path", f"$.{group_name}"),
                "taskId": task_id,
                "status": "待人工确认",
                "reason": "; ".join(cross_errors),
                "attempts": item.get("attempts", 0),
            }
        )
        remaining.append(item)
    return reconcile_pending_confirmations(partial_ir, remaining)


def parse_group_texts(group_texts: Mapping[str, str]) -> dict[str, Any]:
    partial_ir: dict[str, Any] = {"irVersion": "1.0.0"}
    for group_name in PREDECISION_GROUPS:
        text = group_texts.get(group_name, "")
        if not isinstance(text, str) or not text.strip():
            raise ConfirmationError(f"{group_name} 编辑区不能为空")
        try:
            partial_ir[group_name] = json.loads(text)
        except json.JSONDecodeError as error:
            raise ConfirmationError(
                f"{group_name} 不是合法 JSON: 第 {error.lineno} 行第 {error.colno} 列"
            ) from error
    for group_name in OPTIONAL_PREDECISION_GROUPS:
        text = group_texts.get(group_name, "")
        if not isinstance(text, str) or not text.strip():
            continue
        try:
            partial_ir[group_name] = json.loads(text)
        except json.JSONDecodeError as error:
            raise ConfirmationError(
                f"{group_name} 不是合法 JSON: 第 {error.lineno} 行第 {error.colno} 列"
            ) from error
    return partial_ir


def _replace_field_table(
    partial_ir: dict[str, Any], transaction_code: str, correction: Any
) -> None:
    if not isinstance(correction, dict):
        raise ConfirmationError(
            f"待确认字段表 {transaction_code} 必须填写完整 JSON 对象"
        )
    corrected_code = correction.get("transactionCode")
    if corrected_code != transaction_code:
        raise ConfirmationError(f"字段表 transactionCode 必须为 {transaction_code}")
    tables = partial_ir.get("fieldTables")
    if not isinstance(tables, list):
        raise ConfirmationError("fieldTables 必须是 JSON 数组")
    for index, table in enumerate(tables):
        if isinstance(table, dict) and table.get("transactionCode") == transaction_code:
            tables[index] = correction
            return
    tables.append(correction)


def apply_pending_correction(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    pending_index: int,
    correction: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply one correction using the path format emitted by node 1."""
    if pending_index < 0 or pending_index >= len(pending):
        raise ConfirmationError("请选择有效的待确认项")
    updated = copy.deepcopy(partial_ir)
    remaining = copy.deepcopy(pending)
    path = str(remaining[pending_index].get("path", "$"))

    if path == "$":
        if not isinstance(correction, dict):
            raise ConfirmationError("跨分组修正必须是包含 IR 分组的 JSON 对象")
        allowed = {*PREDECISION_GROUPS, *OPTIONAL_PREDECISION_GROUPS}
        unknown = sorted(set(correction) - allowed)
        if unknown:
            raise ConfirmationError("跨分组修正包含未知键: " + ", ".join(unknown))
        if not correction:
            raise ConfirmationError("跨分组修正至少要包含一个 IR 分组")
        updated.update(correction)
    elif path in {
        f"$.{name}" for name in (*PREDECISION_GROUPS, *OPTIONAL_PREDECISION_GROUPS)
    }:
        updated[path[2:]] = correction
    else:
        field_match = re.fullmatch(r"\$\.fieldTables\[([^\]]+)](?:\..+)?", path)
        if not field_match:
            raise ConfirmationError(f"当前确认页不识别路径 {path}，请直接编辑对应分组")
        _replace_field_table(updated, field_match.group(1), correction)

    remaining.pop(pending_index)
    return updated, remaining


def validate_confirmed_ir(partial_ir: dict[str, Any]) -> dict[str, Any]:
    candidate = copy.deepcopy(partial_ir)
    candidate["irVersion"] = "1.0.0"
    candidate = {
        "irVersion": candidate["irVersion"],
        **{name: candidate.get(name) for name in PREDECISION_GROUPS},
    }
    for name in OPTIONAL_PREDECISION_GROUPS:
        if name in partial_ir:
            candidate[name] = partial_ir[name]
    failures = validate_predecision_ir(candidate)
    if failures:
        raise ConfirmationValidationError(failures)
    return candidate


def _automatic_identifier(value: str, prefix: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_.-")
    if not normalized or not re.match(r"^[A-Za-z_]", normalized):
        normalized = f"{prefix}_{normalized or 'DEFAULT'}"
    return normalized[:128]


def _automatic_placeholder(transaction_code: str) -> dict[str, str]:
    normalized = re.sub(r"[^A-Z0-9]+", "_", transaction_code.upper()).strip("_")
    return {
        "referenceType": "DEPLOYMENT_PLACEHOLDER",
        "referenceName": f"TBD_{(normalized or 'TRANSACTION')[:96]}_CRYPTO_ENABLED",
    }


def _automatic_field(
    value: Any,
    *,
    label: str,
    dimensions: set[str],
    actions: list[str],
    depth: int = 0,
) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        actions.append(f"{label} 不是字段对象，已忽略")
        return None
    name = str(value.get("name", "")).strip()
    if not name or re.search(r"\s", name):
        actions.append(f"{label} 缺少可用字段名，已忽略")
        return None

    description = str(value.get("description", "")).strip()
    if not description:
        description = name
        actions.append(f"{label}.{name} 的字段说明采用字段名")

    raw_type = value.get("type") if isinstance(value.get("type"), dict) else {}
    document_type = str(raw_type.get("documentType", "")).strip()
    if not document_type:
        document_type = "文档未明确"
        actions.append(f"{label}.{name} 的文档类型标记为未明确")
    target_type = str(raw_type.get("targetType", "")).upper()
    if target_type not in _TARGET_TYPES:
        target_type = "STRING"
        actions.append(f"{label}.{name} 的目标类型采用 STRING")

    field_type: dict[str, Any] = {
        "documentType": document_type,
        "targetType": target_type,
    }
    for key, minimum in (("length", 1), ("precision", 1), ("scale", 0)):
        raw_number = raw_type.get(key)
        if isinstance(raw_number, int) and not isinstance(raw_number, bool) and raw_number >= minimum:
            field_type[key] = raw_number
    item_type = str(raw_type.get("itemType", "")).upper()
    if target_type == "ARRAY":
        field_type["itemType"] = item_type if item_type in _ITEM_TYPES else "STRING"
        if item_type not in _ITEM_TYPES:
            actions.append(f"{label}.{name} 的数组元素类型采用 STRING")

    raw_sub_fields = value.get("subFields")
    if isinstance(raw_sub_fields, list) and raw_sub_fields:
        if target_type == "ARRAY":
            field_type["itemType"] = "OBJECT"
        elif target_type != "OBJECT":
            actions.append(
                f"{label}.{name} 的 subFields 因父类型不是 OBJECT/ARRAY 已移除"
            )
            raw_sub_fields = None
    else:
        raw_sub_fields = None

    field: dict[str, Any] = {
        "name": name,
        "description": description,
        "type": field_type,
        "required": value.get("required") if isinstance(value.get("required"), bool) else False,
    }
    if not isinstance(value.get("required"), bool):
        actions.append(f"{label}.{name} 的必填标记采用否")
    for key in ("note", "formatHint"):
        if isinstance(value.get(key), str):
            field[key] = value[key]
    required_when = value.get("requiredWhen")
    if isinstance(required_when, str) and required_when.strip():
        field["requiredWhen"] = required_when.strip()[:256]
    # 内联枚举是文档原文的结构化结果，丢掉会让生成物缺 @Pattern 和可选值注释。
    enum_values: list[dict[str, str]] = []
    seen_codes: set[str] = set()
    raw_enum_values = value.get("enumValues")
    if isinstance(raw_enum_values, list):
        for item in raw_enum_values:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "").strip()
            meaning = str(item.get("meaning") or "").strip()
            if not code or not meaning or code in seen_codes:
                continue
            seen_codes.add(code)
            enum_values.append({"code": code[:128], "meaning": meaning[:512]})
    if len(enum_values) >= 2:
        field["enumValues"] = enum_values[:200]
    # 报文示例决定的 XML 元素名必须保留，否则生成物会退回 Java 字段名或中文名。
    document_name = value.get("documentName")
    if isinstance(document_name, str) and document_name.strip():
        field["documentName"] = document_name.strip()
    dimension = value.get("codeDimension")
    if isinstance(dimension, str) and dimension in dimensions:
        field["codeDimension"] = dimension
    elif dimension:
        actions.append(f"{label}.{name} 引用的无效码值维度已移除")
    if raw_sub_fields and depth < 6:
        children: list[dict[str, Any]] = []
        seen_child_names: set[str] = set()
        for index, child in enumerate(raw_sub_fields):
            child_field = _automatic_field(
                child,
                label=f"{label}.{name}.subFields[{index}]",
                dimensions=dimensions,
                actions=actions,
                depth=depth + 1,
            )
            if child_field is None:
                continue
            if child_field["name"] in seen_child_names:
                actions.append(
                    f"{label}.{name}.subFields 的重复字段 {child_field['name']} 已忽略"
                )
                continue
            seen_child_names.add(child_field["name"])
            children.append(child_field)
        if children:
            field["subFields"] = children
    elif raw_sub_fields:
        actions.append(f"{label}.{name} 的 subFields 超过 6 层，已移除")
    return field


def prepare_ir_for_automatic_confirmation(
    partial_ir: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Create the smallest schema-valid IR without requiring manual confirmation."""
    candidate = copy.deepcopy(partial_ir)
    actions: list[str] = []
    raw_transactions = candidate.get("transactions")
    if not isinstance(raw_transactions, list) or not raw_transactions:
        raise ConfirmationError("无法直接生成：接口文档中没有识别到交易清单。")

    raw_communications = (
        candidate.get("communications")
        if isinstance(candidate.get("communications"), list)
        else []
    )
    transactions: list[dict[str, str]] = []
    transaction_codes: set[str] = set()
    for index, raw in enumerate(raw_transactions):
        if not isinstance(raw, dict):
            raise ConfirmationError(f"无法直接生成：第 {index + 1} 项交易不是有效对象。")
        code = str(raw.get("transactionCode", "")).strip()
        if not _TRANSACTION_CODE.fullmatch(code):
            raise ConfirmationError(f"无法直接生成：第 {index + 1} 项交易缺少有效交易码。")
        if code in transaction_codes:
            raise ConfirmationError(f"无法直接生成：交易码 {code} 重复。")
        transaction_codes.add(code)
        name = str(raw.get("transactionName", "")).strip()
        if not name:
            name = code
            actions.append(f"交易 {code} 的名称采用交易码")
        entry_type = str(raw.get("entryType", "")).upper()
        if entry_type not in {"HTTP", "SOCKET"}:
            inferred = next(
                (
                    str(item.get("entryType", "")).upper()
                    for item in raw_communications
                    if isinstance(item, dict)
                    and code in item.get("transactionCodes", [])
                    and str(item.get("entryType", "")).upper() in {"HTTP", "SOCKET"}
                ),
                "",
            )
            if not inferred:
                raise ConfirmationError(
                    f"无法直接生成：请先确认交易 {code} 的入口类型（HTTP 或 SOCKET）。"
                )
            entry_type = inferred
            actions.append(f"交易 {code} 的入口类型与已提取通讯配置保持为 {entry_type}")
        transactions.append(
            {
                "transactionCode": code,
                "transactionName": name,
                "entryType": entry_type,
            }
        )
    candidate["transactions"] = transactions

    code_tables: list[dict[str, Any]] = []
    seen_code_sets: set[str] = set()
    for index, raw in enumerate(
        candidate.get("codeTables") if isinstance(candidate.get("codeTables"), list) else []
    ):
        if not isinstance(raw, dict) or validate_group("codeTables", [raw]):
            actions.append(f"第 {index + 1} 项无效码表已忽略")
            continue
        table = copy.deepcopy(raw)
        table_id = str(table.get("codeSetId", ""))
        if table_id in seen_code_sets:
            actions.append(f"重复码表 {table_id} 已忽略")
            continue
        table["transactionCodes"] = [
            code for code in table.get("transactionCodes", []) if code in transaction_codes
        ]
        if table.get("scope") == "TRANSACTION" and not table["transactionCodes"]:
            actions.append(f"码表 {table_id} 没有可用交易范围，已忽略")
            continue
        if validate_group("codeTables", [table]):
            actions.append(f"码表 {table_id or index + 1} 无法形成有效结构，已忽略")
            continue
        seen_code_sets.add(table_id)
        code_tables.append(table)
    candidate["codeTables"] = code_tables
    dimensions = {str(item["dimensionName"]) for item in code_tables}

    tables_by_code = {
        str(item.get("transactionCode")): item
        for item in candidate.get("fieldTables", [])
        if isinstance(item, dict) and item.get("transactionCode") in transaction_codes
    } if isinstance(candidate.get("fieldTables"), list) else {}
    field_tables: list[dict[str, Any]] = []
    for transaction in transactions:
        code = transaction["transactionCode"]
        raw_table = tables_by_code.get(code, {})
        if not raw_table:
            actions.append(f"交易 {code} 缺少字段表，采用空请求与空应答结构")
        table: dict[str, Any] = {"transactionCode": code}
        if isinstance(raw_table, dict):
            for key in ("requestPayloadName", "responsePayloadName"):
                payload_name = raw_table.get(key)
                if isinstance(payload_name, str) and payload_name.strip():
                    table[key] = payload_name.strip()
        for source_key in ("requestFields", "responseFields"):
            raw_fields = raw_table.get(source_key, []) if isinstance(raw_table, dict) else []
            if not isinstance(raw_fields, list):
                raw_fields = []
                actions.append(f"交易 {code} 的 {source_key} 采用空字段列表")
            normalized_fields: list[dict[str, Any]] = []
            seen_names: set[str] = set()
            for field_index, raw_field in enumerate(raw_fields):
                field = _automatic_field(
                    raw_field,
                    label=f"{code}.{source_key}[{field_index}]",
                    dimensions=dimensions,
                    actions=actions,
                )
                if field is None:
                    continue
                if field["name"] in seen_names:
                    actions.append(f"{code}.{source_key} 的重复字段 {field['name']} 已忽略")
                    continue
                seen_names.add(field["name"])
                normalized_fields.append(field)
            table[source_key] = normalized_fields
        field_tables.append(table)
    candidate["fieldTables"] = field_tables

    raw_crypto = candidate.get("cryptography")
    if isinstance(raw_crypto, dict) and not validate_group("cryptography", raw_crypto):
        global_reference = copy.deepcopy(raw_crypto["globalSwitchReference"])
        policies_by_code = {
            str(item.get("transactionCode")): copy.deepcopy(item)
            for item in raw_crypto.get("policies", [])
            if isinstance(item, dict) and item.get("transactionCode") in transaction_codes
        }
    else:
        global_reference = {
            "referenceType": "DEPLOYMENT_PLACEHOLDER",
            "referenceName": "TBD_GLOBAL_CRYPTO_SWITCH",
        }
        policies_by_code = {}
        actions.append("加解密配置不完整，采用不加密的安全默认策略")
    policies: list[dict[str, Any]] = []
    for transaction in transactions:
        code = transaction["transactionCode"]
        policy = policies_by_code.get(code)
        if policy is None:
            policy = {
                "transactionCode": code,
                "schemeId": "NONE",
                "enabledReference": _automatic_placeholder(code),
                "algorithms": {
                    "keyTransport": "NONE",
                    "payloadCipher": "NONE",
                    "mode": "NONE",
                    "signature": "NONE",
                },
                "ciphertextEncoding": "NONE",
                "keyReferences": [],
            }
            actions.append(f"交易 {code} 的加解密策略采用 NONE")
        policies.append(policy)
    candidate["cryptography"] = {
        "globalSwitchReference": global_reference,
        "policies": policies,
    }

    communications: list[dict[str, Any]] = []
    used_communication_ids: set[str] = set()
    for transaction in transactions:
        code = transaction["transactionCode"]
        entry_type = transaction["entryType"]
        raw = next(
            (
                item for item in raw_communications
                if isinstance(item, dict) and code in item.get("transactionCodes", [])
            ),
            {},
        )
        base_id = str(raw.get("communicationId", "")).strip()
        if not _IDENTIFIER.fullmatch(base_id) or base_id in used_communication_ids:
            base_id = _automatic_identifier(f"{code}_{entry_type}_COMMUNICATION", "COMM")
        suffix = 2
        communication_id = base_id
        while communication_id in used_communication_ids:
            communication_id = f"{base_id[:120]}_{suffix}"
            suffix += 1
        used_communication_ids.add(communication_id)
        message_format = str(raw.get("messageFormat", "")).upper()
        if message_format not in {"JSON", "XML"}:
            message_format = "JSON"
            actions.append(f"交易 {code} 的报文格式采用 JSON")
        character_encoding = str(raw.get("characterEncoding", "")).upper()
        if character_encoding not in {"UTF-8", "GBK"}:
            character_encoding = "UTF-8"
            actions.append(f"交易 {code} 的字符编码采用 UTF-8")
        communication: dict[str, Any] = {
            "communicationId": communication_id,
            "transactionCodes": [code],
            "entryType": entry_type,
            "messageFormat": message_format,
            "characterEncoding": character_encoding,
            "routingStrategy": "METHOD_LEVEL" if entry_type == "HTTP" else "TRANSACTION_CODE",
        }
        if entry_type == "HTTP":
            raw_http = raw.get("http") if isinstance(raw.get("http"), dict) else {}
            endpoint = str(raw_http.get("endpointPath", "")).strip()
            if endpoint == f"/api/{code.lower()}":
                # 旧版本生成的占位路径，改为按接口功能翻译的语义路径。
                endpoint = ""
            if not re.fullmatch(r"/[A-Za-z0-9_./{}-]*", endpoint):
                endpoint = semantic_endpoint_path(
                    str(transaction.get("transactionName", "")), code
                )
                actions.append(f"交易 {code} 的 HTTP 路径采用 {endpoint}")
            content_type = str(raw_http.get("contentType", ""))
            allowed_content_types = {
                "application/json", "application/xml", "text/xml", "text/plain"
            }
            if content_type not in allowed_content_types:
                content_type = "application/json" if message_format == "JSON" else "application/xml"
            communication["http"] = {
                "method": "POST",
                "endpointPath": endpoint,
                "contentType": content_type,
            }
        else:
            raw_socket = raw.get("socket") if isinstance(raw.get("socket"), dict) else {}
            framing = str(raw_socket.get("framing", ""))
            if framing not in {
                "LENGTH_PREFIXED",
                "DELIMITER_TERMINATED",
                "FIXED_LENGTH",
                "BINARY_FRAME",
            }:
                framing = "LENGTH_PREFIXED"
                actions.append(f"交易 {code} 的 Socket 分帧采用 LENGTH_PREFIXED")
            socket: dict[str, Any] = {
                "framing": framing,
                "transactionCodeField": str(raw_socket.get("transactionCodeField", "")).strip() or "transactionCode",
            }
            if framing == "LENGTH_PREFIXED":
                length = raw_socket.get("lengthHeaderBytes")
                socket["lengthHeaderBytes"] = length if isinstance(length, int) and 1 <= length <= 8 else 4
            elif framing == "DELIMITER_TERMINATED":
                socket["delimiter"] = str(raw_socket.get("delimiter", "")) or "\\n"
            elif framing == "BINARY_FRAME":
                for key in (
                    "frameFields",
                    "payloadLengthField",
                    "messageLengthField",
                    "payloadLengthIncludesTrailer",
                    "headerBytes",
                    "trailerBytes",
                    "connectionMode",
                    "timeoutSeconds",
                    "maxFrameBytes",
                    "byteOrder",
                    "lengthIncludesHeader",
                ):
                    if key in raw_socket:
                        socket[key] = copy.deepcopy(raw_socket[key])
            else:
                length = raw_socket.get("fixedLengthBytes")
                socket["fixedLengthBytes"] = length if isinstance(length, int) and length >= 1 else 1
            communication["socket"] = socket
        communications.append(communication)
    candidate["communications"] = communications

    confirmed = validate_confirmed_ir(candidate)
    return confirmed, list(dict.fromkeys(actions))


def export_confirmed_ir(partial_ir: dict[str, Any], output_path: Path) -> Path:
    confirmed = validate_confirmed_ir(partial_ir)
    resolved = output_path.resolve()
    write_text(
        resolved,
        json.dumps(confirmed, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return resolved
