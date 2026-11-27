"""Java rendering primitives shared by the generator and the extender.

The full-project generator (Jinja/profile templates) and the incremental
extender (blueprint-driven renderers) must agree on field types, nested DTO
naming, accessor shape and field documentation. Keeping those rules here
prevents the two paths from drifting apart.
"""

from __future__ import annotations

from typing import Any

from ir_engine.common import java_comment, java_string, upper_first

TARGET_TYPES: dict[str, tuple[str, str | None]] = {
    "STRING": ("String", None),
    "INTEGER": ("Integer", None),
    "LONG": ("Long", None),
    "DECIMAL": ("BigDecimal", "java.math.BigDecimal"),
    "BOOLEAN": ("Boolean", None),
    "DATE": ("LocalDate", "java.time.LocalDate"),
    "DATETIME": ("LocalDateTime", "java.time.LocalDateTime"),
    "OBJECT": ("Map<String, Object>", "java.util.Map"),
    "BINARY": ("byte[]", None),
}

ARRAY_ITEM_TYPES = {
    "STRING": "String",
    "INTEGER": "Integer",
    "LONG": "Long",
    "DECIMAL": "BigDecimal",
    "BOOLEAN": "Boolean",
    "OBJECT": "Map<String, Object>",
}

MAX_NESTING_DEPTH = 6


def nested_key(owner_class: str, field_name: str) -> str:
    return f"{owner_class}.{field_name}"


def nested_dto_class_name(owner_class: str, field_name: str) -> str:
    return owner_class + upper_first(field_name) + "Dto"


def nested_field_definitions(
    fields: list[dict[str, Any]],
    owner_class: str,
    *,
    recursive: bool = False,
) -> list[tuple[str, str, list[dict[str, Any]]]]:
    """Return ``(key, inner_class, sub_fields)`` for nested DTO candidates."""
    result: list[tuple[str, str, list[dict[str, Any]]]] = []
    for field in fields:
        sub_fields = field.get("subFields") or []
        if not sub_fields:
            continue
        type_info = field.get("type") or {}
        target = type_info.get("targetType")
        item = type_info.get("itemType")
        if target != "OBJECT" and not (target == "ARRAY" and item == "OBJECT"):
            continue
        key = nested_key(owner_class, field["name"])
        inner_name = nested_dto_class_name(owner_class, field["name"])
        result.append((key, inner_name, sub_fields))
        if recursive:
            result.extend(
                nested_field_definitions(sub_fields, inner_name, recursive=True)
            )
    return result


def collect_type_imports(fields: list[dict[str, Any]]) -> set[str]:
    """Collect imports needed by fields at any nesting depth."""
    imports: set[str] = set()
    for field in fields:
        type_info = field["type"]
        target_type = type_info["targetType"]
        sub_fields = field.get("subFields") or []
        if target_type == "ARRAY":
            imports.add("java.util.List")
            item_type = type_info.get("itemType", "OBJECT")
            if item_type == "DECIMAL":
                imports.add("java.math.BigDecimal")
            elif item_type == "OBJECT" and not sub_fields:
                imports.add("java.util.Map")
        elif target_type == "OBJECT" and not sub_fields:
            imports.add("java.util.Map")
        elif target_type == "DECIMAL":
            imports.add("java.math.BigDecimal")
        if sub_fields:
            imports.update(collect_type_imports(sub_fields))
    return imports


def field_java_type(
    field: dict[str, Any],
    nested_types: dict[str, str] | None = None,
    owner_class: str | None = None,
) -> tuple[str, set[str]]:
    nested_types = nested_types or {}
    if field.get("encryptedPayload"):
        return "String", set()
    target_type = field["type"]["targetType"]
    field_key = nested_key(owner_class or "", field["name"])

    def inner_class_name() -> str | None:
        value = nested_types.get(field_key)
        if value is None:
            value = nested_types.get(field["name"])
        return value

    if target_type != "ARRAY":
        if target_type == "OBJECT":
            inner_class = inner_class_name()
            if inner_class:
                return inner_class, set()
        java_type, imported = TARGET_TYPES[target_type]
        return java_type, {imported} if imported else set()
    item_type = field["type"].get("itemType", "OBJECT")
    imports = {"java.util.List"}
    if item_type == "DECIMAL":
        imports.add("java.math.BigDecimal")
    elif item_type == "OBJECT":
        inner_class = inner_class_name()
        if inner_class:
            return f"List<{inner_class}>", imports
        imports.add("java.util.Map")
    return f"List<{ARRAY_ITEM_TYPES[item_type]}>", imports


def field_javadoc(field: dict[str, Any]) -> str:
    type_info = field["type"]
    details = [
        java_comment(field["description"]),
        f"文档类型: {java_comment(type_info['documentType'])}",
        f"是否必填: {'是' if field['required'] else '否'}",
    ]
    if "length" in type_info:
        details.append(f"长度: {type_info['length']}")
    if "precision" in type_info:
        details.append(f"精度: {type_info['precision']}")
    if "scale" in type_info:
        details.append(f"小数位: {type_info['scale']}")
    if "formatHint" in field:
        details.append(f"格式: {java_comment(field['formatHint'])}")
    if "codeDimension" in field:
        details.append(f"码值维度: {java_comment(field['codeDimension'])}")
    if field.get("encryptedPayload"):
        details.append("加密载荷: 传输时为密文字符串，编码见加密策略")
    if field.get("note"):
        details.append(f"备注: {java_comment(field['note'])}")
    lines = ["    /**"] + [f"     * {item}" for item in details] + ["     */"]
    return "\n".join(lines)


def accessor_lines(java_type: str, name: str) -> list[str]:
    accessor = upper_first(name)
    return [
        f"    public {java_type} get{accessor}() {{",
        f"        return {name};",
        "    }",
        "",
        f"    public void set{accessor}({java_type} {name}) {{",
        f"        this.{name} = {name};",
        "    }",
        "",
    ]

DEFAULT_SUCCESS_CODE = "000000"
DEFAULT_SUCCESS_MESSAGE = "成功"

RESULT_STATUS_FIELD_NAMES = {
    "status",
    "code",
    "retcode",
    "resultcode",
    "returncode",
    "responsecode",
    "respcode",
    "returnstatus",
    "errorno",
}
RESULT_MESSAGE_FIELD_NAMES = {
    "message",
    "msg",
    "retmsg",
    "errmsg",
    "errormessage",
    "responsemessage",
    "respmsg",
    "returnmessage",
}
_RESULT_SCALAR_TYPES = {"STRING", "INTEGER", "LONG"}


def _result_literal(code: str, target_type: str) -> str:
    if target_type in {"INTEGER", "LONG"}:
        return code.lstrip("0") or "0"
    return java_string(code)


def success_code_for_field(
    field: dict[str, Any],
    code_tables: list[dict[str, Any]],
    transaction_code: str,
) -> str | None:
    """Return the document success code for a field, if a TARGET table declares it."""
    dimension = str(field.get("codeDimension") or "").strip()
    if not dimension:
        return None
    for table in code_tables:
        if str(table.get("dimensionName") or "").strip() != dimension:
            continue
        if str(table.get("codeSetRole") or "").upper() != "TARGET":
            continue
        if str(table.get("scope") or "").upper() == "TRANSACTION":
            codes = {
                str(item) for item in (table.get("transactionCodes") or [])
            }
            if codes and transaction_code not in codes:
                continue
        for value in table.get("values") or []:
            if "成功" in str(value.get("meaning") or ""):
                return str(value.get("code") or "")
    return None


def response_initializer_lines(
    fields: list[dict[str, Any]],
    code_tables: list[dict[str, Any]],
    transaction_code: str,
    *,
    indent: str = "        ",
) -> list[str]:
    """Render deterministic success defaults for a response DTO.

    Only top-level scalar result fields are initialised. A transaction-level
    TARGET code table wins; the public result table is the fallback for fields
    that declare no code dimension. Message fields are text-only.
    """
    lines: list[str] = []
    for field in fields or []:
        if not isinstance(field, dict) or field.get("subFields"):
            continue
        target_type = str(
            (field.get("type") or {}).get("targetType") or ""
        ).upper()
        if target_type not in _RESULT_SCALAR_TYPES:
            continue
        name = str(field.get("name") or "")
        folded = name.casefold()
        accessor = upper_first(name)
        if folded in RESULT_STATUS_FIELD_NAMES:
            code = success_code_for_field(field, code_tables, transaction_code)
            if code is None:
                code = DEFAULT_SUCCESS_CODE
            literal = _result_literal(code, target_type)
            lines.append(f"{indent}response.set{accessor}({literal});")
        elif folded in RESULT_MESSAGE_FIELD_NAMES:
            lines.append(
                f"{indent}response.set{accessor}("
                f"{java_string(DEFAULT_SUCCESS_MESSAGE)});"
            )
    return lines