"""Schema-driven patches for the browser human-confirmation forms."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable
from typing import Any

from ir_engine.common import DEFAULT_SCHEMA, load_json
from ir_pipeline.document import contains_secret_literal
from ir_pipeline.http_paths import semantic_endpoint_path


class ConfirmationFormError(ValueError):
    """Raised when a browser form cannot produce a valid IR patch."""


_SCHEMA = load_json(DEFAULT_SCHEMA)
DEPLOYMENT_REFERENCE_TYPE = "DEPLOYMENT_PLACEHOLDER"
PLATFORM_DEFAULT = "PLATFORM_DEFAULT"


def _enum(definition: str, property_name: str) -> tuple[str, ...]:
    schema = _SCHEMA["$defs"][definition]["properties"][property_name]
    if "enum" in schema:
        return tuple(schema["enum"])
    return tuple(
        value
        for option in schema.get("oneOf", [])
        for value in option.get("enum", [])
    )


ENTRY_TYPES = _enum("Transaction", "entryType")
FIELD_TARGET_TYPES = _enum("FieldType", "targetType")
FIELD_ITEM_TYPES = _enum("FieldType", "itemType")
CODE_SET_ROLES = _enum("CodeTable", "codeSetRole")
CODE_SCOPES = _enum("CodeTable", "scope")
REFERENCE_TYPES = _enum("ConfigReference", "referenceType")
CRYPTO_SCHEMES = _enum("CryptoPolicy", "schemeId")
CRYPTO_MODES = _enum("CryptoAlgorithms", "mode") + (PLATFORM_DEFAULT,)
CIPHERTEXT_ENCODINGS = _enum("CryptoPolicy", "ciphertextEncoding") + (
    PLATFORM_DEFAULT,
)
MESSAGE_FORMATS = _enum("CommunicationBinding", "messageFormat")
CHARACTER_ENCODINGS = _enum("CommunicationBinding", "characterEncoding")
ROUTING_STRATEGIES = _enum("CommunicationBinding", "routingStrategy")
HTTP_CONTENT_TYPES = _enum("HttpBinding", "contentType")
SOCKET_FRAMINGS = _enum("SocketBinding", "framing")

GLOBAL_CRYPTO_SWITCH_PLACEHOLDER = "TBD_GLOBAL_CRYPTO_SWITCH"
DEFAULT_HTTP_ENDPOINT_TEMPLATE = "/{transactionCode}"
LEGACY_HTTP_ENDPOINT_TEMPLATES = frozenset({"/gjj/{transactionCode}"})


def transaction_codes(partial_ir: dict[str, Any]) -> list[str]:
    return [
        str(item.get("transactionCode", ""))
        for item in partial_ir.get("transactions", [])
        if isinstance(item, dict) and item.get("transactionCode")
    ]


def _selected_codes(
    partial_ir: dict[str, Any], selected: Iterable[str] | None, label: str
) -> list[str]:
    known = transaction_codes(partial_ir)
    values = [str(item) for item in (selected or []) if str(item)]
    if not values:
        raise ConfirmationFormError(f"请至少选择一笔需要{label}的交易")
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise ConfirmationFormError("选择了未知交易: " + ", ".join(unknown))
    return [code for code in known if code in values]


def _required(value: Any, label: str) -> str:
    rendered = str(value or "").strip()
    if not rendered:
        raise ConfirmationFormError(f"请填写{label}")
    return rendered


def _integer(
    value: Any,
    label: str,
    *,
    minimum: int = 1,
    maximum: int | None = None,
) -> int:
    if value in (None, ""):
        raise ConfirmationFormError(f"请填写{label}")
    try:
        result = int(value)
    except (TypeError, ValueError) as error:
        raise ConfirmationFormError(f"{label}必须是整数") from error
    if result < minimum or (maximum is not None and result > maximum):
        limit = f"{minimum}-{maximum}" if maximum is not None else f"不小于 {minimum}"
        raise ConfirmationFormError(f"{label}必须为 {limit}")
    return result


def _reference(
    reference_type: str,
    reference_name: str,
    label: str,
    *,
    deployment_placeholder: str,
) -> dict[str, str]:
    if reference_type not in REFERENCE_TYPES:
        raise ConfirmationFormError(f"请选择{label}类型")
    if reference_type == DEPLOYMENT_REFERENCE_TYPE:
        return {
            "referenceType": DEPLOYMENT_REFERENCE_TYPE,
            "referenceName": deployment_placeholder,
        }
    name = _required(reference_name, f"{label}名称")
    if contains_secret_literal(name):
        raise ConfirmationFormError(f"{label}只能填写配置名或别名，不能填写真实密钥值")
    return {"referenceType": reference_type, "referenceName": name}


def _deployment_reference(
    transaction_code: str, setting_name: str
) -> dict[str, str]:
    normalized_code = re.sub(r"[^A-Z0-9]+", "_", transaction_code.upper()).strip(
        "_"
    )
    normalized_setting = re.sub(
        r"[^A-Z0-9]+", "_", setting_name.upper()
    ).strip("_")
    return {
        "referenceType": DEPLOYMENT_REFERENCE_TYPE,
        "referenceName": f"TBD_{normalized_code}_{normalized_setting}",
    }


def apply_transaction_form(
    partial_ir: dict[str, Any], selected: Iterable[str] | None, entry_type: str
) -> dict[str, Any]:
    if entry_type not in ENTRY_TYPES:
        raise ConfirmationFormError("请选择 HTTP 或 SOCKET 入口类型")
    targets = set(_selected_codes(partial_ir, selected, "设置入口类型"))
    updated = copy.deepcopy(partial_ir)
    for transaction in updated.get("transactions", []):
        if transaction.get("transactionCode") in targets:
            transaction["entryType"] = entry_type
    return updated


def _transaction_code_changes(
    previous: list[dict[str, Any]], current: list[dict[str, Any]]
) -> tuple[dict[str, str], list[str]]:
    """Detect renames by position plus an unchanged ``transactionName``.

    A code change with a renamed interface cannot be distinguished from a
    delete plus an add, so it is treated as a deletion and stale references are
    cleaned instead of being silently carried over.
    """
    renamed: dict[str, str] = {}
    removed: list[str] = []
    for index, old in enumerate(previous):
        if not isinstance(old, dict):
            continue
        old_code = str(old.get("transactionCode") or "")
        if not old_code:
            continue
        new = current[index] if index < len(current) else None
        if isinstance(new, dict):
            new_code = str(new.get("transactionCode") or "")
            if new_code == old_code:
                continue
            if (
                new_code
                and old.get("transactionName") == new.get("transactionName")
            ):
                renamed[old_code] = new_code
                continue
        removed.append(old_code)
    return renamed, removed


def reconcile_transaction_code_changes(
    previous_ir: dict[str, Any], candidate_ir: dict[str, Any]
) -> dict[str, Any]:
    """Rewrite transaction-code references after a rename or deletion."""
    reconciled, _ = reconcile_transaction_code_changes_with_summary(
        previous_ir, candidate_ir
    )
    return reconciled


def reconcile_transaction_code_changes_with_summary(
    previous_ir: dict[str, Any], candidate_ir: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Rewrite references and return a compact, log-safe change summary.

    ``candidate_ir`` is mutated in place. Renamed codes keep their configured
    bindings; removed codes have every reference dropped so a stale
    communication can never reach the generation gate. The summary only holds
    counts and code mappings, so it is safe to log without payload dumps.
    """
    summary: dict[str, Any] = {
        "renamed": {},
        "removed": [],
        "affected": {
            "fieldTables": {"renamed": 0, "removed": 0},
            "codeTables": {"rewritten": 0, "droppedCodes": 0},
            "policies": {"renamed": 0, "removed": 0},
            "communications": {"renamed": 0, "removed": 0, "idsRewritten": 0},
        },
    }
    previous = previous_ir.get("transactions")
    current = candidate_ir.get("transactions")
    if not isinstance(previous, list) or not isinstance(current, list):
        return candidate_ir, summary
    renamed, removed = _transaction_code_changes(previous, current)
    summary["renamed"] = dict(renamed)
    summary["removed"] = list(removed)
    if not renamed and not removed:
        return candidate_ir, summary
    removed_set = set(removed)
    affected = summary["affected"]

    def rewrite(code: Any) -> str | None:
        rendered = str(code or "")
        if rendered in removed_set:
            return None
        return renamed.get(rendered, rendered)

    def rewrite_codes(values: Any) -> list[str]:
        result: list[str] = []
        for code in values or []:
            rendered = rewrite(code)
            if rendered is not None and rendered not in result:
                result.append(rendered)
        return result

    field_tables = candidate_ir.get("fieldTables")
    if isinstance(field_tables, list):
        retained_tables: list[Any] = []
        for table in field_tables:
            if not isinstance(table, dict):
                retained_tables.append(table)
                continue
            original = str(table.get("transactionCode") or "")
            rendered = rewrite(original)
            if rendered is None:
                affected["fieldTables"]["removed"] += 1
                continue
            if rendered != original:
                affected["fieldTables"]["renamed"] += 1
            retained_tables.append({**table, "transactionCode": rendered})
        candidate_ir["fieldTables"] = retained_tables

    cryptography = candidate_ir.get("cryptography")
    if isinstance(cryptography, dict):
        policies = cryptography.get("policies")
        if isinstance(policies, list):
            retained_policies: list[Any] = []
            for policy in policies:
                if not isinstance(policy, dict):
                    retained_policies.append(policy)
                    continue
                original = str(policy.get("transactionCode") or "")
                rendered = rewrite(original)
                if rendered is None:
                    affected["policies"]["removed"] += 1
                    continue
                if rendered != original:
                    affected["policies"]["renamed"] += 1
                retained_policies.append({**policy, "transactionCode": rendered})
            cryptography["policies"] = retained_policies

    communications = candidate_ir.get("communications")
    if isinstance(communications, list):
        retained_bindings: list[Any] = []
        for item in communications:
            if not isinstance(item, dict):
                retained_bindings.append(item)
                continue
            original_codes = [str(code) for code in (item.get("transactionCodes") or [])]
            codes = rewrite_codes(original_codes)
            if not codes:
                affected["communications"]["removed"] += 1
                continue
            if codes != original_codes:
                affected["communications"]["renamed"] += 1
            binding = {**item, "transactionCodes": codes}
            communication_id = str(item.get("communicationId") or "")
            for old_code, new_code in renamed.items():
                if communication_id == f"{old_code}_COMMUNICATION":
                    binding["communicationId"] = f"{new_code}_COMMUNICATION"
                    affected["communications"]["idsRewritten"] += 1
                    break
            else:
                for old_code in removed_set:
                    if communication_id == f"{old_code}_COMMUNICATION":
                        binding["communicationId"] = f"{codes[0]}_COMMUNICATION"
                        affected["communications"]["idsRewritten"] += 1
                        break
            retained_bindings.append(binding)
        candidate_ir["communications"] = retained_bindings

    code_tables = candidate_ir.get("codeTables")
    if isinstance(code_tables, list):
        for table in code_tables:
            if not isinstance(table, dict):
                continue
            original_codes = [
                str(code) for code in (table.get("transactionCodes") or [])
            ]
            rewritten = rewrite_codes(original_codes)
            if rewritten != original_codes:
                affected["codeTables"]["rewritten"] += 1
                affected["codeTables"]["droppedCodes"] += len(
                    set(original_codes) - set(rewritten) - set(renamed)
                )
            table["transactionCodes"] = rewritten

    return candidate_ir, summary


def _optional_int(value: Any, label: str, *, minimum: int = 1) -> int | None:
    if value in (None, ""):
        return None
    return _integer(value, label, minimum=minimum)


def apply_field_form(
    partial_ir: dict[str, Any],
    transaction_code: str,
    direction: str,
    field_name: str,
    description: str,
    document_type: str,
    target_type: str,
    required: bool,
    *,
    length: Any = None,
    precision: Any = None,
    scale: Any = None,
    item_type: str | None = None,
    note: str = "",
    code_dimension: str = "",
    format_hint: str = "",
    create_empty_table: bool = False,
) -> dict[str, Any]:
    known = transaction_codes(partial_ir)
    if transaction_code not in known:
        raise ConfirmationFormError("请选择字段表所属交易")
    field_key = {"REQUEST": "requestFields", "RESPONSE": "responseFields"}.get(
        direction
    )
    if not field_key:
        raise ConfirmationFormError("请选择请求字段或应答字段")

    updated = copy.deepcopy(partial_ir)
    tables = updated.setdefault("fieldTables", [])
    table = next(
        (item for item in tables if item.get("transactionCode") == transaction_code),
        None,
    )
    if table is None:
        table = {
            "transactionCode": transaction_code,
            "requestFields": [],
            "responseFields": [],
        }
        tables.append(table)
    if create_empty_table:
        return updated

    name = _required(field_name, "字段名称")
    if target_type not in FIELD_TARGET_TYPES:
        raise ConfirmationFormError("请选择 schema 支持的目标字段类型")
    field_type: dict[str, Any] = {
        "documentType": _required(document_type, "文档原始类型"),
        "targetType": target_type,
    }
    optional_numbers = {
        "length": _optional_int(length, "字段长度"),
        "precision": _optional_int(precision, "字段精度"),
        "scale": _optional_int(scale, "字段小数位", minimum=0),
    }
    field_type.update(
        {key: value for key, value in optional_numbers.items() if value is not None}
    )
    if item_type:
        if item_type not in FIELD_ITEM_TYPES:
            raise ConfirmationFormError("请选择 schema 支持的数组元素类型")
        field_type["itemType"] = item_type

    field: dict[str, Any] = {
        "name": name,
        "description": _required(description, "字段描述"),
        "type": field_type,
        "required": bool(required),
    }
    for key, value in (
        ("note", note),
        ("codeDimension", code_dimension),
        ("formatHint", format_hint),
    ):
        rendered = str(value or "").strip()
        if rendered:
            field[key] = rendered

    fields = table[field_key]
    for index, existing in enumerate(fields):
        if existing.get("name") == name:
            if existing.get("subFields") and target_type in ("OBJECT", "ARRAY"):
                field["subFields"] = existing["subFields"]
            fields[index] = field
            break
    else:
        fields.append(field)
    return updated


def _code_value_rows(rows: Any) -> list[dict[str, str]]:
    if hasattr(rows, "values") and hasattr(rows.values, "tolist"):
        rows = rows.values.tolist()
    values: list[dict[str, str]] = []
    for row in rows or []:
        if isinstance(row, dict):
            code, meaning = row.get("code"), row.get("meaning")
        elif isinstance(row, (list, tuple)):
            code = row[0] if len(row) > 0 else ""
            meaning = row[1] if len(row) > 1 else ""
        else:
            continue
        rendered_code = str(code or "").strip()
        rendered_meaning = str(meaning or "").strip()
        if rendered_code or rendered_meaning:
            if not rendered_code or not rendered_meaning:
                raise ConfirmationFormError("每行码值都必须同时填写代码和含义")
            values.append({"code": rendered_code, "meaning": rendered_meaning})
    if not values:
        raise ConfirmationFormError("请至少填写一条码值")
    return values


def apply_code_table_form(
    partial_ir: dict[str, Any],
    selected_table: str,
    code_set_id: str,
    dimension_name: str,
    dimension_description: str,
    code_set_role: str,
    scope: str,
    selected_transactions: Iterable[str] | None,
    value_rows: Any,
) -> dict[str, Any]:
    if code_set_role not in CODE_SET_ROLES:
        raise ConfirmationFormError("请选择码表角色")
    if scope not in CODE_SCOPES:
        raise ConfirmationFormError("请选择码表作用域")
    transaction_values: list[str] = []
    if scope == "TRANSACTION":
        transaction_values = _selected_codes(
            partial_ir, selected_transactions, "限定码表作用域"
        )
    table = {
        "codeSetId": _required(code_set_id, "码表 ID"),
        "dimensionName": _required(dimension_name, "维度名称"),
        "dimensionDescription": _required(dimension_description, "维度描述"),
        "codeSetRole": code_set_role,
        "scope": scope,
        "transactionCodes": transaction_values,
        "values": _code_value_rows(value_rows),
    }
    updated = copy.deepcopy(partial_ir)
    tables = updated.setdefault("codeTables", [])
    if selected_table and selected_table != "__new__":
        for index, existing in enumerate(tables):
            if existing.get("codeSetId") == selected_table:
                tables[index] = table
                break
        else:
            tables.append(table)
    else:
        tables.append(table)
    return updated


def apply_crypto_form(
    partial_ir: dict[str, Any],
    selected_transactions: Iterable[str] | None,
    global_reference_type: str,
    global_reference_name: str,
    scheme_id: str,
    enabled_reference_type: str,
    enabled_reference_name: str,
    mode: str,
    ciphertext_encoding: str,
    key_reference_type: str,
    peer_public_key_name: str,
    self_private_key_name: str,
    static_symmetric_key_name: str,
    session_key_length: Any,
    use_deployment_placeholders: bool = False,
    respect_explicit_values: bool = False,
) -> dict[str, Any]:
    targets = _selected_codes(partial_ir, selected_transactions, "设置加密策略")
    if scheme_id not in CRYPTO_SCHEMES:
        raise ConfirmationFormError("请选择加密方案")
    existing_crypto = partial_ir.get("cryptography", {})
    if not isinstance(existing_crypto, dict):
        existing_crypto = {}
    existing_policies = {
        item.get("transactionCode"): item
        for item in existing_crypto.get("policies", [])
        if isinstance(item, dict) and item.get("transactionCode")
    }
    bulk_defer = use_deployment_placeholders and len(targets) > 1

    def complete_reference(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and value.get("referenceType") in REFERENCE_TYPES
            and bool(str(value.get("referenceName", "")).strip())
        )

    def deferred_scalar(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and value.get("referenceType") == DEPLOYMENT_REFERENCE_TYPE
            and bool(str(value.get("referenceName", "")).strip())
        )

    def resolve_reference(
        reference_type: str,
        reference_name: str,
        label: str,
        deployment_placeholder: str,
        existing: Any,
        *,
        allow_form_value: bool = True,
    ) -> dict[str, str]:
        if reference_type == DEPLOYMENT_REFERENCE_TYPE:
            return _reference(
                reference_type,
                reference_name,
                label,
                deployment_placeholder=deployment_placeholder,
            )
        if use_deployment_placeholders and complete_reference(existing):
            return copy.deepcopy(existing)
        if (
            allow_form_value
            and reference_type in REFERENCE_TYPES
            and str(reference_name or "").strip()
        ):
            return _reference(
                reference_type,
                reference_name,
                label,
                deployment_placeholder=deployment_placeholder,
            )
        if use_deployment_placeholders:
            return _reference(
                DEPLOYMENT_REFERENCE_TYPE,
                "",
                label,
                deployment_placeholder=deployment_placeholder,
            )
        return _reference(
            reference_type,
            reference_name,
            label,
            deployment_placeholder=deployment_placeholder,
        )

    def resolve_choice(
        value: Any,
        allowed: set[str],
        existing: Any,
        transaction_code: str,
        setting_name: str,
        error_message: str,
    ) -> str | dict[str, str]:
        if value == PLATFORM_DEFAULT:
            return _deployment_reference(transaction_code, setting_name)
        if respect_explicit_values and value in allowed:
            return value
        if use_deployment_placeholders and (
            (isinstance(existing, str) and existing in allowed)
            or deferred_scalar(existing)
        ):
            return copy.deepcopy(existing)
        if not bulk_defer and value in allowed:
            return value
        if use_deployment_placeholders:
            return _deployment_reference(transaction_code, setting_name)
        raise ConfirmationFormError(error_message)

    def resolve_session_key_length(
        value: Any, existing: Any, transaction_code: str
    ) -> int | dict[str, str]:
        if value == PLATFORM_DEFAULT:
            return _deployment_reference(transaction_code, "SESSION_KEY_LENGTH_BYTES")
        if respect_explicit_values and value not in (None, ""):
            return _integer(value, "会话密钥长度", minimum=16, maximum=64)
        if use_deployment_placeholders:
            if isinstance(existing, int) and 16 <= existing <= 64:
                return existing
            if deferred_scalar(existing):
                return copy.deepcopy(existing)
            if bulk_defer or value in (None, ""):
                return _deployment_reference(
                    transaction_code, "SESSION_KEY_LENGTH_BYTES"
                )
        return _integer(value, "会话密钥长度", minimum=16, maximum=64)

    global_reference = resolve_reference(
        global_reference_type,
        global_reference_name,
        "全局加密开关引用",
        GLOBAL_CRYPTO_SWITCH_PLACEHOLDER,
        existing_crypto.get("globalSwitchReference"),
    )

    def policy_values(transaction_code: str) -> dict[str, Any]:
        existing_policy = existing_policies.get(transaction_code, {})
        compatible_policy = (
            existing_policy if existing_policy.get("schemeId") == scheme_id else {}
        )
        existing_key_references = {
            item.get("purpose"): item.get("reference")
            for item in compatible_policy.get("keyReferences", [])
            if isinstance(item, dict) and item.get("purpose")
        }
        enabled_reference = resolve_reference(
            enabled_reference_type,
            enabled_reference_name,
            "策略启用引用",
            _deployment_reference(
                transaction_code, "CRYPTO_POLICY_SWITCH"
            )["referenceName"],
            existing_policy.get("enabledReference"),
            allow_form_value=not bulk_defer,
        )
        common = {
            "schemeId": scheme_id,
            "enabledReference": enabled_reference,
        }
        if scheme_id == "NONE":
            return {
                **common,
                "algorithms": {
                    "keyTransport": "NONE",
                    "payloadCipher": "NONE",
                    "mode": "NONE",
                    "signature": "NONE",
                },
                "ciphertextEncoding": "NONE",
                "keyReferences": [],
            }
        if scheme_id == "ENVELOPE_SM2_SM4":
            resolved_mode = resolve_choice(
                mode,
                {"ECB", "CBC", "GCM"},
                compatible_policy.get("algorithms", {}).get("mode"),
                transaction_code,
                "CRYPTO_MODE",
                "信封加密模式请选择 ECB、CBC、GCM 或平台默认",
            )
            resolved_encoding = resolve_choice(
                ciphertext_encoding,
                {"BASE64", "HEX"},
                compatible_policy.get("ciphertextEncoding"),
                transaction_code,
                "CIPHERTEXT_ENCODING",
                "请选择 BASE64、HEX 或平台默认密文编码",
            )
            length = resolve_session_key_length(
                session_key_length,
                compatible_policy.get("sessionKey", {}).get("lengthBytes"),
                transaction_code,
            )
            return {
                **common,
                "algorithms": {
                    "keyTransport": "SM2",
                    "payloadCipher": "SM4",
                    "mode": resolved_mode,
                    "signature": "NONE",
                },
                "ciphertextEncoding": resolved_encoding,
                "keyReferences": [
                    {
                        "purpose": "PEER_PUBLIC_KEY",
                        "reference": resolve_reference(
                            key_reference_type,
                            peer_public_key_name,
                            "对端公钥引用",
                            _deployment_reference(
                                transaction_code, "PEER_PUBLIC_KEY"
                            )["referenceName"],
                            existing_key_references.get("PEER_PUBLIC_KEY"),
                            allow_form_value=not bulk_defer,
                        ),
                    },
                    {
                        "purpose": "SELF_PRIVATE_KEY",
                        "reference": resolve_reference(
                            key_reference_type,
                            self_private_key_name,
                            "本方私钥引用",
                            _deployment_reference(
                                transaction_code, "SELF_PRIVATE_KEY"
                            )["referenceName"],
                            existing_key_references.get("SELF_PRIVATE_KEY"),
                            allow_form_value=not bulk_defer,
                        ),
                    },
                ],
                "sessionKey": {"perMessage": True, "lengthBytes": length},
            }
        resolved_encoding = resolve_choice(
            ciphertext_encoding,
            {"BASE64", "HEX"},
            compatible_policy.get("ciphertextEncoding"),
            transaction_code,
            "CIPHERTEXT_ENCODING",
            "请选择 BASE64、HEX 或平台默认密文编码",
        )
        return {
            **common,
            "algorithms": {
                "keyTransport": "NONE",
                "payloadCipher": "SM4",
                "mode": "ECB",
                "signature": "NONE",
            },
            "ciphertextEncoding": resolved_encoding,
            "keyReferences": [
                {
                    "purpose": "STATIC_SYMMETRIC_KEY",
                    "reference": resolve_reference(
                        key_reference_type,
                        static_symmetric_key_name,
                        "静态对称密钥引用",
                        _deployment_reference(
                            transaction_code, "STATIC_SYMMETRIC_KEY"
                        )["referenceName"],
                        existing_key_references.get("STATIC_SYMMETRIC_KEY"),
                        allow_form_value=not bulk_defer,
                    ),
                }
            ],
        }

    updated = copy.deepcopy(partial_ir)
    for code in targets:
        existing_policies[code] = {
            "transactionCode": code,
            **policy_values(code),
        }
    ordered = [
        existing_policies[code]
        for code in transaction_codes(updated)
        if code in existing_policies
    ]
    updated["cryptography"] = {
        "globalSwitchReference": global_reference,
        "policies": ordered,
    }
    return updated


def _existing_http_paths(partial_ir: dict[str, Any]) -> dict[str, str]:
    """Collect endpointPath already extracted from the document, by trade code."""
    paths: dict[str, str] = {}
    for item in partial_ir.get("communications") or []:
        if not isinstance(item, dict):
            continue
        http = item.get("http")
        if not isinstance(http, dict):
            continue
        endpoint = str(http.get("endpointPath") or "").strip()
        if not endpoint:
            continue
        for code in item.get("transactionCodes") or []:
            paths[str(code)] = endpoint
    return paths


def _endpoint(
    template: str,
    transaction_code: str,
    target_count: int,
    routing_strategy: str,
    existing_endpoint: str = "",
    transaction_name: str = "",
) -> str:
    explicit = str(template or "").strip()
    automatic = (
        not explicit
        or explicit == DEFAULT_HTTP_ENDPOINT_TEMPLATE
        or explicit in LEGACY_HTTP_ENDPOINT_TEMPLATES
    )
    if existing_endpoint and automatic:
        return existing_endpoint
    if automatic:
        # 文档没有给出 URL 时，按接口功能翻译成有语义的英文路径。
        return semantic_endpoint_path(transaction_name, transaction_code)
    value = explicit
    if (
        routing_strategy == "METHOD_LEVEL"
        and target_count > 1
        and "{transactionCode}" not in value
    ):
        raise ConfirmationFormError(
            "同时应用多笔交易时，端点路径必须包含 {transactionCode} 占位符"
        )
    return value.replace("{transactionCode}", transaction_code.lower())


def _transaction_name(partial_ir: dict[str, Any], code: str) -> str:
    for item in partial_ir.get("transactions") or []:
        if isinstance(item, dict) and str(item.get("transactionCode")) == code:
            return str(item.get("transactionName") or "")
    return ""


def apply_communication_form(
    partial_ir: dict[str, Any],
    selected_transactions: Iterable[str] | None,
    entry_type: str,
    message_format: str,
    character_encoding: str,
    routing_strategy: str,
    *,
    endpoint_template: str = "",
    content_type: str = "",
    framing: str = "",
    transaction_code_field: str = "",
    length_header_bytes: Any = None,
    delimiter: str = "",
    fixed_length_bytes: Any = None,
) -> dict[str, Any]:
    targets = _selected_codes(partial_ir, selected_transactions, "设置通讯入口")
    if entry_type not in ENTRY_TYPES:
        raise ConfirmationFormError("请选择 HTTP 或 SOCKET 入口类型")
    if message_format not in MESSAGE_FORMATS:
        raise ConfirmationFormError("请选择报文格式")
    if character_encoding not in CHARACTER_ENCODINGS:
        raise ConfirmationFormError("请选择字符集")

    if entry_type == "HTTP":
        if routing_strategy not in {"METHOD_LEVEL", "DIRECT_MANAGER"}:
            raise ConfirmationFormError(
                "HTTP 路由请选择 METHOD_LEVEL 或 DIRECT_MANAGER"
            )
        if content_type not in HTTP_CONTENT_TYPES:
            raise ConfirmationFormError("请选择 HTTP Content-Type")
    else:
        routing_strategy = "TRANSACTION_CODE"
        if framing not in SOCKET_FRAMINGS:
            raise ConfirmationFormError("请选择 Socket 分帧方式")

    updated = copy.deepcopy(partial_ir)
    existing_paths = _existing_http_paths(partial_ir)
    selected_set = set(targets)
    retained: list[dict[str, Any]] = []
    for item in updated.get("communications", []):
        if not isinstance(item, dict):
            continue
        remaining_codes = [
            code
            for code in item.get("transactionCodes", [])
            if code not in selected_set
        ]
        if remaining_codes:
            retained.append({**item, "transactionCodes": remaining_codes})
    for code in targets:
        identifier = code if re.match(r"^[A-Za-z_]", code) else f"TX_{code}"
        binding: dict[str, Any] = {
            "communicationId": f"{identifier}_COMMUNICATION",
            "transactionCodes": [code],
            "entryType": entry_type,
            "messageFormat": message_format,
            "characterEncoding": character_encoding,
            "routingStrategy": routing_strategy,
        }
        if entry_type == "HTTP":
            binding["http"] = {
                "method": "POST",
                "endpointPath": _endpoint(
                    endpoint_template,
                    code,
                    len(targets),
                    routing_strategy,
                    existing_paths.get(code, ""),
                    _transaction_name(partial_ir, code),
                ),
                "contentType": content_type,
            }
        else:
            socket: dict[str, Any] = {
                "framing": framing,
                "transactionCodeField": _required(
                    transaction_code_field, "Socket 交易码字段"
                ),
            }
            if framing == "LENGTH_PREFIXED":
                socket["lengthHeaderBytes"] = _integer(
                    length_header_bytes, "长度头字节数", minimum=1, maximum=8
                )
            elif framing == "DELIMITER_TERMINATED":
                socket["delimiter"] = _required(delimiter, "报文分隔符")
            elif framing == "BINARY_FRAME":
                existing = next(
                    (
                        item.get("socket")
                        for item in partial_ir.get("communications") or []
                        if isinstance(item, dict)
                        and code in (item.get("transactionCodes") or [])
                        and isinstance(item.get("socket"), dict)
                        and str(item["socket"].get("framing") or "") == "BINARY_FRAME"
                    ),
                    None,
                )
                if not existing:
                    raise ConfirmationFormError(
                        "定长帧布局只能由文档提取生成；请先补齐 frameFields"
                    )
                socket = copy.deepcopy(existing)
                socket["transactionCodeField"] = _required(
                    transaction_code_field, "Socket 交易码字段"
                )
            else:
                socket["fixedLengthBytes"] = _integer(
                    fixed_length_bytes, "固定报文长度", minimum=1
                )
            binding["socket"] = socket
        retained.append(binding)
    order = {code: index for index, code in enumerate(transaction_codes(updated))}
    retained.sort(
        key=lambda item: min(
            (order.get(code, len(order)) for code in item.get("transactionCodes", [])),
            default=len(order),
        )
    )
    updated["communications"] = retained
    return updated
