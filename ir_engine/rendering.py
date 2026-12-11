"""Java rendering primitives shared by the generator and the extender.

The full-project generator (Jinja/profile templates) and the incremental
extender (blueprint-driven renderers) must agree on field types, nested DTO
naming, accessor shape and field documentation. Keeping those rules here
prevents the two paths from drifting apart.
"""

from __future__ import annotations

import re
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
    if field_is_fixed_length(field):
        details.append(
            f"定长: {type_info['length']}（{field_padding_mode(field) or '未声明补位方向'}）"
        )
    if "precision" in type_info:
        details.append(f"精度: {type_info['precision']}")
    if "scale" in type_info:
        details.append(f"小数位: {type_info['scale']}")
    if "formatHint" in field:
        details.append(f"格式: {java_comment(field['formatHint'])}")
    if "codeDimension" in field:
        details.append(f"码值维度: {java_comment(field['codeDimension'])}")
    enum_codes = field_enum_codes(field)
    if enum_codes:
        details.append(f"可选值: {_enum_display(field, enum_codes)}")
    required_when = field_required_when(field)
    if required_when:
        details.append(f"条件必填: {java_comment(required_when)}")
    default_value = field_default_value(field)
    if default_value is not None:
        details.append(f"固定值/默认值: {java_comment(default_value)}")
    if field.get("encryptedPayload"):
        details.append("加密载荷: 传输时为密文字符串，编码见加密策略")
    if field.get("note"):
        details.append(f"备注: {java_comment(field['note'])}")
    lines = ["    /**"] + [f"     * {item}" for item in details] + ["     */"]
    return "\n".join(lines)


#: 文档显式声明“定长”时，生成侧按定长约束（补位）处理。
FIXED_LENGTH_MARKERS = ("定长", "固定长度", "固定长", "定长字符")

_DEFAULT_VALUE_RE = re.compile(
    r"(?:固定值|默认值|缺省值|固定为|默认为|填入固定值)\s*[：:=]?\s*"
    r"[“\"']?([^\s，,；;。、\"'“”]+)"
)
_EMPTY_DEFAULT_TOKENS = {"空", "无", "NULL", "null", "None", "none", "~", "-", "/"}
_DATE_TOKEN_PATTERNS = (
    ("yyyy", r"\d{4}"),
    ("YYYY", r"\d{4}"),
    ("SSS", r"\d{3}"),
    ("MM", r"\d{2}"),
    ("dd", r"\d{2}"),
    ("DD", r"\d{2}"),
    ("HH", r"\d{2}"),
    ("hh", r"\d{2}"),
    ("mm", r"\d{2}"),
    ("ss", r"\d{2}"),
    ("YY", r"\d{2}"),
)
_SAFE_REGEX_LITERALS = {" ", "-", "/", ":"}
_SAFE_ENUM_CODE_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _field_type(field: dict[str, Any]) -> dict[str, Any]:
    value = field.get("type")
    return value if isinstance(value, dict) else {}


def field_is_fixed_length(field: dict[str, Any]) -> bool:
    """文档在类型/备注/描述里显式声明定长且给出了长度。"""
    type_info = _field_type(field)
    if str(type_info.get("targetType") or "").upper() != "STRING":
        return False
    length = type_info.get("length")
    if not isinstance(length, int) or length <= 0:
        return False
    evidence = " ".join(
        str(field.get(key) or "")
        for key in ("documentType", "note", "description", "formatHint")
    )
    evidence += str(type_info.get("documentType") or "")
    if any(negation in evidence for negation in ("非定长", "不定长", "不固定", "非固定")):
        return False
    return any(marker in evidence for marker in FIXED_LENGTH_MARKERS)


def field_padding_mode(field: dict[str, Any]) -> str | None:
    """返回文档声明的补位方式描述，例如“右补空格”“左补零”；未声明时为空。"""
    text = " ".join(
        str(field.get(key) or "") for key in ("note", "description", "formatHint")
    )
    direction = ""
    if "左补" in text:
        direction = "左补"
    elif "右补" in text:
        direction = "右补"
    if not direction:
        return None
    if "零" in text or "0" in text:
        return f"{direction}零"
    return f"{direction}空格"


def field_enum_codes(field: dict[str, Any]) -> list[str]:
    """字段内联枚举的码值列表（去重并保持文档顺序）。"""
    values = field.get("enumValues")
    if not isinstance(values, list):
        return []
    codes: list[str] = []
    for item in values:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if code and code not in codes:
            codes.append(code)
    return codes


def _enum_display(field: dict[str, Any], codes: list[str]) -> str:
    meanings: dict[str, str] = {}
    for item in field.get("enumValues") or []:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip()
            if code:
                meanings[code] = str(item.get("meaning") or "").strip()
    parts = [f"{code}-{meanings[code]}" if meanings.get(code) else code for code in codes]
    return "；".join(parts)


def enum_pattern(codes: list[str]) -> str | None:
    """把安全的枚举码值拼成 Java 正则；含正则元字符的码值返回 None。"""
    if len(codes) < 2 or not all(_SAFE_ENUM_CODE_RE.fullmatch(code) for code in codes):
        return None
    return "^(?:" + "|".join(re.escape(code) for code in codes) + ")$"


def format_hint_regex(hint: str) -> str | None:
    """把文档格式声明（YYYYMMDD、yyyy-MM-dd HH:mm:ss、0.00 等）转成正则。"""
    text = str(hint or "").strip().replace("（", "(").replace("）", ")")
    if not text:
        return None
    if re.fullmatch(r"[0#,.]+", text) and "0" in text:
        _int_part, _, fraction = text.partition(".")
        if fraction:
            return r"^\d+\.\d" + r"\d" * (len(fraction) - 1) + "$"
        return r"^\d+$"
    parts: list[str] = []
    index = 0
    matched_token = False
    while index < len(text):
        for token, pattern in _DATE_TOKEN_PATTERNS:
            if text.startswith(token, index):
                parts.append(pattern)
                index += len(token)
                matched_token = True
                break
        else:
            char = text[index]
            if char.isalpha():
                return None
            if char in _SAFE_REGEX_LITERALS:
                parts.append(char)
            else:
                parts.append(re.escape(char))
            index += 1
    regex = "".join(parts)
    if not matched_token or r"\d" not in regex:
        return None
    return "^" + regex + "$"


def field_required_when(field: dict[str, Any]) -> str:
    """文档给出的条件必填原文；required 为真时条件规则没有额外价值。"""
    if field.get("required"):
        return ""
    return str(field.get("requiredWhen") or "").strip()


def field_default_value(field: dict[str, Any]) -> str | None:
    """从备注/描述中读取固定值或默认值原文。"""
    if field.get("encryptedPayload"):
        return None
    text = " ".join(
        str(field.get(key) or "") for key in ("note", "description")
    )
    match = _DEFAULT_VALUE_RE.search(text)
    if not match:
        return None
    value = match.group(1).strip().strip("，,。；;")
    if not value or value in _EMPTY_DEFAULT_TOKENS:
        return None
    # 备注里常见“默认值以参数为准”这类说明，不是可初始化常量。
    if len(value) > 16 or re.search(r"[以按见由和与的]", value):
        return None
    return value


def fixed_length_pad_expression(
    field: dict[str, Any], java_type: str, reference: str = "CommonUtil"
) -> str | None:
    """定长字段的补位表达式；文档未声明补位方向时按银行惯例右补空格。"""
    if java_type != "String" or not field_is_fixed_length(field):
        return None
    length = _field_type(field).get("length")
    padding = field_padding_mode(field) or ""
    method = "padLeft" if "左补" in padding else "padRight"
    return f"{reference}.{method}({field['name']}, {length})"


def field_default_literal(field: dict[str, Any]) -> str | None:
    """把固定值/默认值转成 Java 初始化表达式；类型不匹配时返回 None。"""
    raw = field_default_value(field)
    if raw is None:
        return None
    target = str(_field_type(field).get("targetType") or "")
    if target == "STRING":
        return java_string(raw)
    if target == "INTEGER" and re.fullmatch(r"-?\d{1,9}", raw):
        return raw
    if target == "LONG" and re.fullmatch(r"-?\d{1,18}", raw):
        return f"{raw}L"
    if target == "DECIMAL" and re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
        return f'new BigDecimal("{raw}")'
    if target == "BOOLEAN" and raw.lower() in {"true", "false", "y", "n", "是", "否"}:
        return "true" if raw.lower() in {"true", "y", "是"} else "false"
    return None



def accessor_lines(
    java_type: str, name: str, *, assignment: str | None = None
) -> list[str]:
    accessor = upper_first(name)
    return [
        f"    public {java_type} get{accessor}() {{",
        f"        return {name};",
        "    }",
        "",
        f"    public void set{accessor}({java_type} {name}) {{",
        f"        {assignment or f'this.{name} = {name};'}",
        "    }",
        "",
    ]


_REQUIRED_WHEN_VALUE_RE = re.compile(r"为\s*[“\"']?([^，,；;。\s时]+)")


def _condition_source_field(
    field: dict[str, Any], siblings: list[dict[str, Any]], rule: str
) -> tuple[dict[str, Any], str] | None:
    """把“当交易类型为01时必填”解析成（同层字段，取值）二元组。"""
    match = _REQUIRED_WHEN_VALUE_RE.search(rule)
    if not match:
        return None
    code = match.group(1).strip()
    best: tuple[int, dict[str, Any]] | None = None
    for candidate in siblings:
        if candidate is field:
            continue
        if str(_field_type(candidate).get("targetType") or "").upper() != "STRING":
            continue
        description = str(candidate.get("description") or "").strip()
        if len(description) < 2 or description not in rule:
            continue
        if best is None or len(description) > best[0]:
            best = (len(description), candidate)
    if best is None:
        return None
    return best[1], code


def _presence_check(field: dict[str, Any]) -> str:
    name = field["name"]
    target = str(_field_type(field).get("targetType") or "").upper()
    if target == "STRING" or field.get("encryptedPayload"):
        return f"this.{name} == null || this.{name}.isEmpty()"
    return f"this.{name} == null"


def has_conditional_rules(fields: list[dict[str, Any]]) -> bool:
    return any(field_required_when(field) for field in fields)


def conditional_validation_method(fields: list[dict[str, Any]]) -> str:
    """生成 DTO 的条件必填运行时校验方法；没有条件规则时返回空串。"""
    rules = [field for field in fields if field_required_when(field)]
    if not rules:
        return ""
    lines = [
        "    /** 文档条件必填规则的运行时校验；无法自动解析的规则保留 TODO。 */",
        "    public void validate() {",
    ]
    for field in rules:
        rule = field_required_when(field)
        resolved = _condition_source_field(field, fields, rule)
        if resolved is None:
            lines.append(
                f"        // TODO 条件必填规则未能自动解析，需人工补齐：{java_comment(rule)}"
            )
            continue
        source, code = resolved
        lines.extend(
            [
                f'        if ("{code}".equals(this.{source["name"]}) '
                f"&& ({_presence_check(field)})) {{",
                "            throw new IllegalArgumentException("
                + java_string(f"字段 {field['name']} 条件必填：{rule}")
                + ");",
                "        }",
            ]
        )
    lines.append("    }")
    return "\n".join(lines)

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