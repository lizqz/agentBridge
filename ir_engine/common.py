"""Shared IR loading, validation, naming, and rendering helpers."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from string import Template
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from ir.validate_ir import json_path, semantic_errors

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA = PROJECT_ROOT / "ir" / "interface-adapter-ir.schema.json"

CONTRACT_CLASSES = {
    "INTERACT": "InteractApi",
    "PUSH_DATA": "PushDataApi",
    "OPERATE": "OperateApi",
}

JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch",
    "char", "class", "const", "continue", "default", "do", "double",
    "else", "enum", "extends", "final", "finally", "float", "for",
    "goto", "if", "implements", "import", "instanceof", "int",
    "interface", "long", "native", "new", "package", "private",
    "protected", "public", "return", "short", "static", "strictfp",
    "super", "switch", "synchronized", "this", "throw", "throws",
    "transient", "try", "void", "volatile", "while", "true", "false",
    "null",
}


class IRValidationError(ValueError):
    """Raised when an IR cannot safely drive deterministic generation."""

    def __init__(self, failures: list[str]):
        super().__init__("IR validation failed:\n- " + "\n- ".join(failures))
        self.failures = failures


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def validate_and_load_ir(ir_path: Path, schema_path: Path = DEFAULT_SCHEMA) -> dict[str, Any]:
    schema = load_json(schema_path)
    ir = load_json(ir_path)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    schema_failures = [
        f"{json_path(error.absolute_path)}: {error.message}"
        for error in validator.iter_errors(ir)
    ]
    schema_failures.sort()
    failures = schema_failures or semantic_errors(ir)
    if failures:
        raise IRValidationError(failures)
    return ir


def canonical_ir_hash(ir: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json(ir).encode("utf-8"))


def _field_dimensions(fields: list[dict[str, Any]]) -> list[str]:
    dimensions: list[str] = []
    for field in fields:
        if "codeDimension" in field:
            dimensions.append(field["codeDimension"])
        dimensions.extend(_field_dimensions(field.get("subFields") or []))
    return dimensions


def referenced_code_tables(ir: dict[str, Any]) -> list[dict[str, Any]]:
    """Return code tables referenced by a field, plus every GLOBAL code table.

    GLOBAL tables (for example a business-type dictionary declared inline in
    prose) have no field ``codeDimension`` to point at them; dropping them
    silently loses document enums, so they are always kept.
    """
    referenced_dimensions = {
        dimension
        for table in ir["fieldTables"]
        for direction in ("requestFields", "responseFields")
        for dimension in _field_dimensions(table[direction])
    }
    return [
        table
        for table in ir["codeTables"]
        if table["dimensionName"] in referenced_dimensions
        or str(table.get("scope") or "").upper() == "GLOBAL"
    ]


COMMON_RESULT_CODE_SET_ID = "COMMON_RESULT"
COMMON_RESULT_DIMENSION = "COMMON_RESULT"
COMMON_RESULT_TABLE: dict[str, Any] = {
    "codeSetId": COMMON_RESULT_CODE_SET_ID,
    "dimensionName": COMMON_RESULT_DIMENSION,
    "dimensionDescription": "公共成功失败码",
    "codeSetRole": "TARGET",
    "scope": "GLOBAL",
    "transactionCodes": [],
    "values": [
        {"code": "000000", "meaning": "成功"},
        {"code": "999999", "meaning": "失败"},
    ],
}


def code_tables_for_generation(ir: dict[str, Any]) -> list[dict[str, Any]]:
    """Return tables rendered into ``GeneratedCodeEnum``.

    The public success/failure table is always present so generated services
    have a documented fallback value even when the document declares no
    result code set. It is appended last and never duplicated.
    """
    tables = referenced_code_tables(ir)
    if any(
        str(table.get("codeSetId") or "") == COMMON_RESULT_CODE_SET_ID
        for table in tables
    ):
        return list(tables)
    return [*tables, COMMON_RESULT_TABLE]


def is_java_identifier(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", value)) and (
        value not in JAVA_KEYWORDS
    )


def require_java_field_names(ir: dict[str, Any]) -> None:
    failures: list[str] = []
    for table in ir["fieldTables"]:
        for direction in ("requestFields", "responseFields"):
            for field in table[direction]:
                if not is_java_identifier(field["name"]):
                    failures.append(
                        f"{table['transactionCode']}.{direction}.{field['name']} "
                        "不是合法 Java 字段名；IR 必须在决策阶段明确可落地名称"
                    )
    if failures:
        raise IRValidationError(failures)


def java_string(value: str) -> str:
    """Return a Java-safe quoted string using JSON-compatible escapes."""
    return json.dumps(value, ensure_ascii=False)


def java_comment(value: str) -> str:
    return " ".join(value.replace("*/", "* /").split())


def upper_first(value: str) -> str:
    return value[:1].upper() + value[1:]


def transaction_contract_class(class_base_name: str) -> str:
    return f"{class_base_name}Contract"


def java_constant(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").upper()
    if not result or result[0].isdigit():
        result = "VALUE_" + result
    return result


def java_class_from_id(value: str, suffix: str = "") -> str:
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", value) if part]
    result = "".join(part[:1].upper() + part[1:].lower() for part in parts)
    if not result or result[0].isdigit():
        result = "Value" + result
    return result + suffix


def package_path(base_package: str) -> Path:
    return Path(*base_package.split("."))


def render_template(template_dir: Path, template_name: str, **values: str) -> str:
    source = (template_dir / template_name).read_text(encoding="utf-8")
    return Template(source).substitute(values)


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(content.rstrip() + "\n")
