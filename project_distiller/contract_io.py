"""Load, validate, hash, and persist project-distiller JSON contracts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .errors import ContractValidationError

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
SKELETON_TEMPLATE_SCHEMA = SCHEMA_DIR / "skeleton-template.v1.schema.json"
GENERATION_BLUEPRINT_SCHEMA = SCHEMA_DIR / "generation-blueprint.v1.schema.json"


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_contract(document: dict[str, Any], schema_path: str | Path) -> None:
    schema = load_json(schema_path)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    failures = sorted(
        
            f"{_json_path(error.absolute_path)}: {error.message}"
            for error in validator.iter_errors(document)
        
    )
    if failures:
        raise ContractValidationError("JSON 契约校验失败：\n- " + "\n- ".join(failures))


def write_contract(
    document: dict[str, Any],
    *,
    schema_path: str | Path,
    output_path: str | Path,
) -> Path:
    validate_contract(document, schema_path)
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return destination


def _json_path(parts: Any) -> str:
    result = "$"
    for part in parts:
        result += f"[{part}]" if isinstance(part, int) else f".{part}"
    return result
