"""Deterministic Java project generation from a validated complete IR.

Generation is split into two phases (Spring Initializr / OpenAPI Generator
style):

- ``scaffold`` writes the one-time project shell: Maven poms, README, the
  ``.ir-engine-ignore`` protection file and a scaffold manifest. It is
  idempotent and never overwrites an existing scaffold.
- ``emit`` writes IR-driven transaction artifacts (DTOs, managers, entries,
  metadata constants). Emission is repeatable: previously emitted files are
  refreshed while files protected by ``.ir-engine-ignore`` and user bodies
  inside managed anchors are preserved.

The exact technology style is selected by an
:class:`~ir_engine.emitters.base.EmitterProfile`. No LLM or network call
participates in generation.
"""

from __future__ import annotations

import argparse
import json
import logging

import shutil
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ir_engine import __version__, skeleton
from ir_engine.common import (
    CONTRACT_CLASSES,
    DEFAULT_SCHEMA,
    IRValidationError,
    canonical_ir_hash,
    canonical_json,
    java_class_from_id,
    java_comment,
    java_constant,
    java_string,
    package_path,
    referenced_code_tables,
    require_java_field_names,
    sha256_file,
    transaction_contract_class,
    upper_first,
    validate_and_load_ir,
    write_text,
)
from ir_engine.emitters import DEFAULT_PROFILE_NAME, EmitterProfile, get_profile
from ir_engine.naming import code_constant
from ir_engine.managed import (
    IGNORE_FILE,
    IgnoreRules,
    ProjectWriter,
    ensure_ignore_file,
)
from ir_engine.templating import TemplateEngine

HERE = Path(__file__).resolve().parent
TEMPLATE_DIR = HERE / "templates"
LOGGER = logging.getLogger(__name__)
OUTPUT_MARKER = ".ir-engine-output"
MANIFEST_NAME = "generation-manifest.json"
SCAFFOLD_MANIFEST = "scaffold-manifest.json"

#: Version of the built-in template pack; bumped when base templates change.
TEMPLATE_PACK_VERSION = "2"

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


@dataclass
class GenerationContext:
    output_dir: Path
    ir: dict[str, Any]
    manifest: dict[str, Any]
    profile: EmitterProfile
    engine: TemplateEngine
    writer: ProjectWriter

    @property
    def project(self) -> dict[str, Any]:
        return self.ir["generationDecisions"]["project"]


def _prepare_scaffold_dir(output_dir: Path, clean: bool) -> None:
    """Create the output directory; allow regeneration only of marked dirs."""
    output_dir = output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        if (output_dir / SCAFFOLD_MANIFEST).is_file():
            return
        marker = output_dir / OUTPUT_MARKER
        if not clean:
            raise FileExistsError(
                f"output directory is not empty: {output_dir}; use --clean only for a generated directory"
            )
        if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != __version__:
            raise ValueError(f"refusing to clean an unmarked directory: {output_dir}")
        for child in output_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    output_dir.mkdir(parents=True, exist_ok=True)
    write_text(output_dir / OUTPUT_MARKER, __version__)


def _scaffold_files(output_dir: Path) -> set[str]:
    path = output_dir / SCAFFOLD_MANIFEST
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return {str(item).replace("\\", "/") for item in data.get("files", [])}


def _prune_empty_dirs(root: Path) -> None:
    for directory in sorted(
        (path for path in root.rglob("*") if path.is_dir()),
        key=lambda item: len(item.parts),
        reverse=True,
    ):
        try:
            directory.rmdir()
        except OSError:
            pass


def _assert_scaffolded(output_dir: Path) -> None:
    if not (
        (output_dir / OUTPUT_MARKER).is_file()
        or (output_dir / SCAFFOLD_MANIFEST).is_file()
    ):
        raise FileExistsError(
            f"project is not scaffolded: {output_dir}; run scaffold first"
        )


def _previous_generation_manifest(output_dir: Path) -> dict[str, Any]:
    manifest_path = output_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _remove_orphan_files(
    output_dir: Path,
    previous_emitted: set[str],
    current_emitted: set[str],
    rules: IgnoreRules,
) -> None:
    """Delete previously emitted files the new emit no longer owns."""
    for relative in sorted(previous_emitted):
        if relative in current_emitted or rules.matches(relative):
            continue
        target = output_dir / relative
        if target.is_file():
            target.unlink()
    _prune_empty_dirs(output_dir)


def _validate_generation_contract(ir: dict[str, Any]) -> None:
    """Reject name collisions before creating any output files."""
    failures: list[str] = []
    decisions = ir["generationDecisions"]
    artifact_groups = {
        "classBaseName": [],
        "requestClassName": [],
        "responseClassName": [],
        "interactClassName": [],
        "managerClassName": [],
        "contextClassName": [],
    }
    for artifact in decisions["artifactNames"]:
        for key, names in artifact_groups.items():
            names.append(artifact[key])
    for key, names in artifact_groups.items():
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            failures.append(f"artifactNames.{key} 生成路径冲突: {', '.join(duplicates)}")

    transaction_constants = [
        java_constant(item["transactionCode"]) for item in ir["transactions"]
    ]
    duplicate_constants = sorted(
        {name for name in transaction_constants if transaction_constants.count(name) > 1}
    )
    if duplicate_constants:
        failures.append("交易码生成常量名冲突: " + ", ".join(duplicate_constants))

    code_classes = [
        java_class_from_id(item["codeSetId"], "Code")
        for item in referenced_code_tables(ir)
    ]
    duplicate_code_classes = sorted(
        {name for name in code_classes if code_classes.count(name) > 1}
    )
    if duplicate_code_classes:
        failures.append("码表生成类名冲突: " + ", ".join(duplicate_code_classes))

    transaction_by_code = {
        item["transactionCode"]: item for item in ir["transactions"]
    }
    entry_paths = [
        (
            "controller" if transaction_by_code[item["transactionCode"]]["entryType"] == "HTTP" else "socket",
            item["classBaseName"]
            + (
                "Controller"
                if transaction_by_code[item["transactionCode"]]["entryType"] == "HTTP"
                else "SocketHandler"
            ),
        )
        for item in decisions["artifactNames"]
    ]
    duplicate_entry_paths = sorted(
        {name for name in entry_paths if entry_paths.count(name) > 1}
    )
    if duplicate_entry_paths:
        failures.append(
            "入口生成路径冲突: "
            + ", ".join(f"{package}/{name}" for package, name in duplicate_entry_paths)
        )

    for table in ir["fieldTables"]:
        for direction in ("requestFields", "responseFields"):
            accessors = [upper_first(field["name"]) for field in table[direction]]
            duplicates = sorted(
                {name for name in accessors if accessors.count(name) > 1}
            )
            if duplicates:
                failures.append(
                    f"{table['transactionCode']}.{direction} getter/setter 名冲突: "
                    + ", ".join(duplicates)
                )
    if failures:
        raise IRValidationError(failures)



def _unique_constant(name: str, used: set[str]) -> str:
    candidate = name
    index = 2
    while candidate in used:
        candidate = f"{name}_{index}"
        index += 1
    used.add(candidate)
    return candidate


def _nested_key(owner_class: str, field_name: str) -> str:
    return f"{owner_class}.{field_name}"


def _collect_type_imports(fields: list[dict[str, Any]]) -> set[str]:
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
            imports.update(_collect_type_imports(sub_fields))
    return imports


def _field_java_type(
    field: dict[str, Any],
    nested_types: dict[str, str] | None = None,
    owner_class: str | None = None,
) -> tuple[str, set[str]]:
    nested_types = nested_types or {}
    if field.get("encryptedPayload"):
        return "String", set()
    target_type = field["type"]["targetType"]
    field_key = _nested_key(owner_class or "", field["name"])

    def inner_class_name() -> str | None:
        value = nested_types.get(field_key)
        if value is None:
            value = nested_types.get(field["name"])
        return value

    if target_type != "ARRAY":
        # OBJECT 字段：如果在 nested_types 里有对应的内部类，用内部类；否则退化为 Map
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


def _field_javadoc(field: dict[str, Any]) -> str:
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


def _render_dto(
    engine: TemplateEngine,
    profile: EmitterProfile,
    base_package: str,
    package_suffix: str,
    class_name: str,
    base_class_name: str,
    fields: list[dict[str, Any]],
    _depth: int = 0,
    nested_outputs: dict[str, str] | None = None,
) -> str:
    """Render a DTO class; nested subFields become separate top-level classes."""
    MAX_DEPTH = 6

    # --- Phase 1: collect all nested (inner-class) requirements ---
    # nested_defs maps "innerKey" -> (innerClassName, subFields_list)
    nested_defs: dict[str, tuple[str, list[dict[str, Any]]]] = {}

    def _walk_collect(sub_fields: list[dict[str, Any]], parent_class: str, depth: int) -> None:
        if depth >= MAX_DEPTH:
            raise IRValidationError(
                [f"字段 {parent_class} 的嵌套层级超过上限 {MAX_DEPTH}"]
            )
        for f in sub_fields:
            sf = f.get("subFields")
            if not sf:
                continue
            tt = f["type"]["targetType"]
            if tt not in ("OBJECT", "ARRAY"):
                raise IRValidationError(
                    [
                        f"字段 {parent_class}.{f['name']} 声明了 subFields，"
                        f"但类型为 {tt}；嵌套字段只允许 OBJECT 或 ARRAY[OBJECT]"
                    ]
                )
            if tt == "ARRAY" and f["type"].get("itemType") != "OBJECT":
                raise IRValidationError(
                    [
                        f"字段 {parent_class}.{f['name']} 声明了 subFields，"
                        "但数组元素类型不是 OBJECT"
                    ]
                )
            inner_name = parent_class + upper_first(f["name"]) + "Dto"
            key = _nested_key(parent_class, f["name"])
            if key in nested_defs:
                continue
            nested_defs[key] = (inner_name, sf)
        # Deeper levels are rendered by the recursive _render_dto call for
        # this inner class; collecting them here would emit duplicates.

    _walk_collect(fields, class_name, _depth)

    # --- Phase 2: build nested_types map for _field_java_type ---
    # Maps "OwnerClass.fieldName" -> inner class name, so same-named fields
    # nested under different parents cannot collide.
    nested_types: dict[str, str] = {
        key: inner_name for key, (inner_name, _sf) in nested_defs.items()
    }

    # --- Phase 3: render the outer class fields/methods ---
    declarations: list[str] = []
    methods: list[str] = []
    imports: set[str] = set()
    imports.update(_collect_type_imports(fields))
    if _depth == 0:  # only top-level extends base class
        imports.add(f"{base_package}.{package_suffix}.base.{base_class_name}")
        class_annotations, class_imports = profile.dto_class_annotations()
        imports.update(class_imports)
    else:
        class_annotations, class_imports = (), ()
    field_rows: list[dict[str, Any]] = []

    for field in fields:
        java_type, type_imports = _field_java_type(
            field, nested_types=nested_types, owner_class=class_name
        )
        imports.update(type_imports)
        annotations: list[str] = []
        annotation_imports: set[str] = set()
        if _depth == 0:
            annotations, annotation_imports = profile.dto_field_annotations(field)
            imports.update(annotation_imports)
        name = field["name"]
        accessor = upper_first(name)
        declarations.append(_field_javadoc(field))
        declarations.extend(f"    {annotation}" for annotation in annotations)
        declarations.extend(
            [
                f"    private {java_type} {name};",
                "",
            ]
        )
        methods.extend(
            [
                f"    public {java_type} get{accessor}() {{",
                f"        return {name};",
                "    }",
                "",
                f"    public void set{accessor}({java_type} {name}) {{",
                f"        this.{name} = {name};",
                "    }",
                "",
            ]
        )
        field_rows.append(
            {
                "name": name,
                "accessor": accessor,
                "type": java_type,
                "required": bool(field.get("required")),
                "javadoc": _field_javadoc(field),
                "annotations": list(annotations),
            }
        )

    # --- Phase 4: render nested classes as separate top-level files ---
    if nested_outputs is not None:
        for inner_name, sf in nested_defs.values():
            inner_source = _render_dto(
                engine=engine,
                profile=profile,
                base_package=base_package,
                package_suffix=package_suffix,
                class_name=inner_name,
                base_class_name="",
                fields=sf,
                _depth=_depth + 1,
                nested_outputs=nested_outputs,
            )
            nested_outputs[inner_name] = inner_source

    # --- Phase 5: assemble final source ---
    import_block = "\n".join(f"import {item};" for item in sorted(imports))
    if _depth == 0:
        return engine.render(
            profile.template("dto"),
            {
                "package": f"{base_package}.{package_suffix}",
                "imports": import_block,
                "imports_list": sorted(imports),
                "class_name": class_name,
                "base_class": base_class_name,
                "class_annotations": "\n".join(class_annotations),
                "class_annotations_list": list(class_annotations),
                "fields": "\n".join(declarations).rstrip(),
                "methods": "\n".join(methods).rstrip(),
                "field_rows": field_rows,
                "inner_classes": "",
            },
        )
    return engine.render(
        "nested-dto.java.tpl",
        {
            "package": f"{base_package}.{package_suffix}",
            "imports": import_block,
            "class_name": class_name,
            "fields": "\n".join(declarations).rstrip(),
            "methods": "\n".join(methods).rstrip(),
        },
    )


def _extract_class_body(source: str) -> str:
    """Given a full Java class source from _render_dto, extract the body portion."""
    lines = source.splitlines()
    body_start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("public class ") and "{" in line:
            body_start = i + 1
            break
    if body_start is None:
        return source
    body_lines = lines[body_start:]
    # Strip trailing closing brace
    while body_lines and body_lines[-1].strip() == "}":
        body_lines.pop()
    # Also strip the import block and blank lines before the class
    # Actually we only want the member declarations and methods
    return "\n".join(body_lines).strip()


def _write_api_module(ctx: GenerationContext) -> None:
    project = ctx.project
    module = project["modules"]["api"]
    base_package = project["basePackage"]
    java_root = ctx.output_dir / module / "src/main/java" / package_path(base_package)
    artifacts = ctx.ir["generationDecisions"]["artifactNames"]
    field_by_tx = {item["transactionCode"]: item for item in ctx.ir["fieldTables"]}

    for suffix, class_name in (("in", "BaseRequest"), ("out", "BaseResponse")):
        path = java_root / suffix / "base" / f"{class_name}.java"
        ctx.writer.write(
            path,
            ctx.engine.render(
                ctx.profile.template("empty-class"),
                {
                    "package": f"{base_package}.{suffix}.base",
                    "class_name": class_name,
                    "description": "公共报文基类；字段只允许由具体交易的 IR 字段表声明。",
                },
            ),
        )

    contract_artifacts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for artifact in artifacts:
        contract_artifacts[artifact["apiContract"]].append(artifact)
        table = field_by_tx[artifact["transactionCode"]]
        request_path = java_root / "in" / f"{artifact['requestClassName']}.java"
        response_path = java_root / "out" / f"{artifact['responseClassName']}.java"
        request_nested: dict[str, str] = {}
        request_source = _render_dto(
            ctx.engine,
            ctx.profile,
            base_package,
            "in",
            artifact["requestClassName"],
            "BaseRequest",
            table["requestFields"],
            nested_outputs=request_nested,
        )
        ctx.writer.write(request_path, request_source)
        for inner_name, inner_source in request_nested.items():
            ctx.writer.write(java_root / "in" / f"{inner_name}.java", inner_source)

        response_nested: dict[str, str] = {}
        response_source = _render_dto(
            ctx.engine,
            ctx.profile,
            base_package,
            "out",
            artifact["responseClassName"],
            "BaseResponse",
            table["responseFields"],
            nested_outputs=response_nested,
        )
        ctx.writer.write(response_path, response_source)
        for inner_name, inner_source in response_nested.items():
            ctx.writer.write(java_root / "out" / f"{inner_name}.java", inner_source)

        ctx.manifest["transactions"].append(
            {
                **artifact,
                "requestFields": [field["name"] for field in table["requestFields"]],
                "responseFields": [field["name"] for field in table["responseFields"]],
                "requestSource": str(request_path.relative_to(ctx.output_dir)),
                "responseSource": str(response_path.relative_to(ctx.output_dir)),
                "requestNestedSources": [
                    {
                        "className": name,
                        "source": str(
                            (java_root / "in" / f"{name}.java").relative_to(
                                ctx.output_dir
                            )
                        ),
                    }
                    for name in request_nested
                ],
                "responseNestedSources": [
                    {
                        "className": name,
                        "source": str(
                            (java_root / "out" / f"{name}.java").relative_to(
                                ctx.output_dir
                            )
                        ),
                    }
                    for name in response_nested
                ],
            }
        )

    for contract, class_name in CONTRACT_CLASSES.items():
        selected = sorted(
            contract_artifacts.get(contract, []), key=lambda item: item["transactionCode"]
        )
        imports: list[str] = []
        methods: list[str] = []
        for artifact in selected:
            imports.extend(
                [
                    f"import {base_package}.in.{artifact['requestClassName']};",
                    f"import {base_package}.out.{artifact['responseClassName']};",
                ]
            )
            transaction_contract = transaction_contract_class(
                artifact["classBaseName"]
            )
            methods.append(
                f"    /** 交易 {java_comment(artifact['transactionCode'])} 的单方法契约。 */\n"
                f"    interface {transaction_contract} extends {class_name} {{\n"
                f"        {artifact['responseClassName']} {artifact['apiMethodName']}("
                f"{artifact['requestClassName']} request);\n"
                "    }"
            )
        ctx.writer.write(
            java_root / "api" / f"{class_name}.java",
            ctx.engine.render(
                ctx.profile.template("api"),
                {
                    "package": f"{base_package}.api",
                    "imports": "\n".join(sorted(imports)),
                    "class_name": class_name,
                    "methods": "\n\n".join(methods),
                },
            ),
        )


_TOKEN_FIELD_NAMES = {"token", "accesstoken", "access_token"}
_ERROR_STATUS_NAMES = {"status", "code", "retcode", "resultcode", "returncode"}
_ERROR_MESSAGE_NAMES = {"message", "msg", "retmsg", "errmsg", "errormessage"}


def _iter_fields(fields: list[dict[str, Any]]):
    for field in fields or []:
        if not isinstance(field, dict):
            continue
        yield field
        yield from _iter_fields(field.get("subFields") or [])


def _transaction_fields(
    ctx: GenerationContext, transaction_code: str, direction: str
):
    for table in ctx.ir["fieldTables"]:
        if table["transactionCode"] != transaction_code:
            continue
        yield from _iter_fields(table.get(direction) or [])


def _has_token_field(ctx: GenerationContext) -> bool:
    return any(
        str(field.get("name") or "").casefold() in _TOKEN_FIELD_NAMES
        for table in ctx.ir["fieldTables"]
        for direction in ("requestFields", "responseFields")
        for field in _iter_fields(table.get(direction) or [])
    )


def _token_request_field(
    ctx: GenerationContext, transaction_code: str
) -> str | None:
    for field in _transaction_fields(ctx, transaction_code, "requestFields"):
        if str(field.get("name") or "").casefold() in _TOKEN_FIELD_NAMES:
            return str(field["name"])
    return None


def _error_field_names(ctx: GenerationContext) -> tuple[str, str]:
    status: str | None = None
    message: str | None = None
    for table in ctx.ir["fieldTables"]:
        for field in _iter_fields(table.get("responseFields") or []):
            name = str(field.get("name") or "")
            folded = name.casefold()
            if status is None and folded in _ERROR_STATUS_NAMES:
                status = name
            if message is None and folded in _ERROR_MESSAGE_NAMES:
                message = name
    return status or "code", message or "message"


def _write_service_infrastructure(
    ctx: GenerationContext, java_root: Path, base_package: str
) -> None:
    if _has_token_field(ctx):
        ctx.writer.write(
            java_root / "security" / "InMemoryTokenStore.java",
            ctx.engine.render(
                ctx.profile.template("token-store"),
                {"package": f"{base_package}.security"},
            ),
        )
        ctx.writer.write(
            java_root / "security" / "TokenService.java",
            ctx.engine.render(
                ctx.profile.template("token-service"),
                {"package": f"{base_package}.security", "base_package": base_package},
            ),
        )
    status_field, message_field = _error_field_names(ctx)
    ctx.writer.write(
        java_root / "web" / "GlobalExceptionHandler.java",
        ctx.engine.render(
            ctx.profile.template("exception-handler"),
            {
                "package": f"{base_package}.web",
                "base_package": base_package,
                "status_field_java": java_string(status_field),
                "message_field_java": java_string(message_field),
            },
        ),
    )


def _write_impl_transactions(ctx: GenerationContext) -> None:
    decisions = ctx.ir["generationDecisions"]
    project = ctx.project
    module = project["modules"]["impl"]
    base_package = project["basePackage"]
    java_root = ctx.output_dir / module / "src/main/java" / package_path(base_package)
    transactions = {item["transactionCode"]: item for item in ctx.ir["transactions"]}
    communications = {
        tx: binding
        for binding in ctx.ir["communications"]
        for tx in binding["transactionCodes"]
    }
    stubs = {item["transactionCode"]: item for item in decisions["businessStubs"]}
    manifest_transactions = {
        item["transactionCode"]: item for item in ctx.manifest["transactions"]
    }
    layered = ctx.profile.name == "spring-boot"
    if layered:
        _write_service_infrastructure(ctx, java_root, base_package)

    for artifact in sorted(decisions["artifactNames"], key=lambda item: item["transactionCode"]):
        tx = artifact["transactionCode"]
        stub = stubs[tx]
        transaction = transactions[tx]
        communication = communications[tx]
        contract_class = CONTRACT_CLASSES[artifact["apiContract"]]
        transaction_contract = transaction_contract_class(artifact["classBaseName"])
        manager_path = java_root / "manager" / f"{artifact['managerClassName']}.java"
        interact_path = java_root / "impl" / f"{artifact['interactClassName']}.java"
        repository_class = artifact["classBaseName"] + "Repository"
        repository_inmemory_class = "InMemory" + repository_class
        if layered:
            repository_path = java_root / "repository" / f"{repository_class}.java"
            repository_impl_path = (
                java_root / "repository" / f"{repository_inmemory_class}.java"
            )
            ctx.writer.write(
                repository_path,
                ctx.engine.render(
                    ctx.profile.template("repository"),
                    {
                        "package": f"{base_package}.repository",
                        "base_package": base_package,
                        "repository_class": repository_class,
                        "request_class": artifact["requestClassName"],
                        "response_class": artifact["responseClassName"],
                    },
                ),
            )
            ctx.writer.write(
                repository_impl_path,
                ctx.engine.render(
                    ctx.profile.template("repository-inmemory"),
                    {
                        "package": f"{base_package}.repository",
                        "base_package": base_package,
                        "repository_class": repository_class,
                        "repository_inmemory_class": repository_inmemory_class,
                        "request_class": artifact["requestClassName"],
                        "response_class": artifact["responseClassName"],
                    },
                ),
            )
        else:
            context_path = (
                java_root / "manager" / f"{artifact['contextClassName']}.java"
            )
            ctx.writer.write(
                context_path,
                ctx.engine.render(
                    ctx.profile.template("context"),
                    {
                        "package": f"{base_package}.manager",
                        "base_package": base_package,
                        "context_class": artifact["contextClassName"],
                        "request_class": artifact["requestClassName"],
                        "response_class": artifact["responseClassName"],
                    },
                ),
            )
        if layered:
            token_field = _token_request_field(ctx, tx)
            has_token = _has_token_field(ctx)
            manager_values = {
                "package": f"{base_package}.manager",
                "base_package": base_package,
                "manager_class": artifact["managerClassName"],
                "repository_class": repository_class,
                "request_class": artifact["requestClassName"],
                "response_class": artifact["responseClassName"],
                "transaction_code_java": java_string(tx),
                "token_imports": (
                    f"\nimport {base_package}.security.TokenService;"
                    if has_token
                    else ""
                ),
                "token_fields": (
                    "\n    private final TokenService tokenService;"
                    if has_token
                    else ""
                ),
                "token_ctor_params": (
                    ", TokenService tokenService" if has_token else ""
                ),
                "token_ctor_assign": (
                    "\n        this.tokenService = tokenService;"
                    if has_token
                    else ""
                ),
                "token_guard": (
                    f"        tokenService.verify(request.get{upper_first(token_field)}());\n"
                    if token_field
                    else ""
                ),
            }
        else:
            manager_values = {
                "package": f"{base_package}.manager",
                "base_package": base_package,
                "manager_class": artifact["managerClassName"],
                "context_class": artifact["contextClassName"],
                "request_class": artifact["requestClassName"],
                "response_class": artifact["responseClassName"],
                "method_name": stub["methodName"],
                "responsibility": java_comment(stub["responsibility"]),
            }
        # Manager files keep user bodies inside managed anchors on re-emit.
        ctx.writer.write(
            manager_path,
            ctx.engine.render(ctx.profile.template("manager"), manager_values),
            merge=True,
        )
        ctx.writer.write(
            interact_path,
            ctx.engine.render(
                ctx.profile.template("interact"),
                {
                    "package": f"{base_package}.impl",
                    "base_package": base_package,
                    "interact_class": artifact["interactClassName"],
                    "contract_class": contract_class,
                    "transaction_contract": transaction_contract,
                    "manager_class": artifact["managerClassName"],
                    "request_class": artifact["requestClassName"],
                    "response_class": artifact["responseClassName"],
                    "api_method": artifact["apiMethodName"],
                },
            ),
        )
        hooks = ctx.profile.entry_annotations(
            transaction["entryType"], communication, transaction
        )
        if transaction["entryType"] == "HTTP":
            entry_class = artifact["classBaseName"] + "Controller"
            entry_package = "controller"
            entry_metadata = {
                "transactionCode": tx,
                "entryType": "HTTP",
                "communicationId": communication["communicationId"],
                **communication["http"],
                "messageFormat": communication["messageFormat"],
                "characterEncoding": communication["characterEncoding"],
                "routingStrategy": communication["routingStrategy"],
            }
        else:
            entry_class = artifact["classBaseName"] + "SocketHandler"
            entry_package = "socket"
            entry_metadata = {
                "transactionCode": tx,
                "entryType": "SOCKET",
                "communicationId": communication["communicationId"],
                **communication["socket"],
                "messageFormat": communication["messageFormat"],
                "characterEncoding": communication["characterEncoding"],
                "routingStrategy": communication["routingStrategy"],
            }
        entry_path = java_root / Path(*entry_package.split(".")) / f"{entry_class}.java"
        ctx.writer.write(
            entry_path,
            ctx.engine.render(
                ctx.profile.template("entry"),
                {
                    "package": f"{base_package}.{entry_package}",
                    "base_package": base_package,
                    "entry_class": entry_class,
                    "interact_class": artifact["interactClassName"],
                    "request_class": artifact["requestClassName"],
                    "response_class": artifact["responseClassName"],
                    "api_method": artifact["apiMethodName"],
                    "transaction_code": java_string(tx),
                    "communication_json": java_string(canonical_json(entry_metadata)),
                    "extra_imports": "\n".join(
                        f"import {item};" for item in sorted(hooks.extra_imports)
                    ),
                    "class_annotations": "\n".join(hooks.class_annotations),
                    "method_annotations": "\n".join(
                        f"    {item}" for item in hooks.method_annotations
                    ),
                    "parameter_annotations": "".join(
                        f"{item} " for item in hooks.parameter_annotations
                    ),
                },
            ),
        )
        manifest_item = manifest_transactions[tx]
        update = {
            "managerSource": str(manager_path.relative_to(ctx.output_dir)),
            "interactSource": str(interact_path.relative_to(ctx.output_dir)),
            "entrySource": str(entry_path.relative_to(ctx.output_dir)),
            "entryClassName": entry_class,
        }
        if layered:
            update["repositorySource"] = str(
                repository_path.relative_to(ctx.output_dir)
            )
            update["repositoryImplementationSource"] = str(
                repository_impl_path.relative_to(ctx.output_dir)
            )
        else:
            update["contextSource"] = str(
                context_path.relative_to(ctx.output_dir)
            )
        manifest_item.update(update)
        if layered and transaction["entryType"] == "HTTP":
            test_path = (
                ctx.output_dir
                / module
                / "src/test/java"
                / package_path(base_package)
                / "controller"
                / f"{entry_class}Test.java"
            )
            ctx.writer.write(
                test_path,
                ctx.engine.render(
                    ctx.profile.template("controller-test"),
                    {
                        "package": f"{base_package}.controller",
                        "entry_class": entry_class,
                        "endpoint_java": java_string(
                            communication["http"]["endpointPath"]
                        ),
                        "content_type_java": java_string(
                            communication["http"]["contentType"]
                        ),
                    },
                ),
            )
            manifest_item["testSource"] = str(
                test_path.relative_to(ctx.output_dir)
            )
        stub_manifest = {
            **stub,
            "source": str(manager_path.relative_to(ctx.output_dir)),
        }
        if layered:
            stub_manifest["methodName"] = "bizProcess"
        else:
            stub_manifest["contextClassName"] = artifact["contextClassName"]
        ctx.manifest["businessStubs"].append(stub_manifest)


def _constant_lines(items: list[dict[str, Any]], id_key: str) -> str:
    lines: list[str] = []
    used: set[str] = set()
    for index, item in enumerate(items, start=1):
        base = java_constant(str(item[id_key]))
        name = base if base not in used else f"{base}_{index:03d}"
        used.add(name)
        lines.append(
            f"    public static final String {name} = {java_string(canonical_json(item))};"
        )
    return "\n".join(lines)


def _write_metadata_layers(ctx: GenerationContext) -> None:
    decisions = ctx.ir["generationDecisions"]
    project = ctx.project
    module = project["modules"]["impl"]
    base_package = project["basePackage"]
    java_root = ctx.output_dir / module / "src/main/java" / package_path(base_package)

    crypto_constants = (
        "    public static final String GLOBAL_SWITCH_REFERENCE = "
        + java_string(canonical_json(ctx.ir["cryptography"]["globalSwitchReference"]))
        + ";"
    )
    policy_constants = _constant_lines(
        ctx.ir["cryptography"]["policies"], "transactionCode"
    )
    if policy_constants:
        crypto_constants = crypto_constants + "\n" + policy_constants

    constant_specs = [
        (
            "utils",
            "GeneratedAdaptationSeams",
            "适配缝元数据；具体适配由人工或专门任务实现。",
            decisions["adaptationSeams"],
            "seamId",
        ),
        (
            "config",
            "GeneratedRegionProfileItems",
            "地区档案项元数据；运行时值必须由引用指定的外部来源注入。",
            decisions["regionProfileItems"],
            "itemName",
        ),
    ]
    for package_suffix, class_name, description, items, id_key in constant_specs:
        ctx.writer.write(
            java_root / package_suffix / f"{class_name}.java",
            ctx.engine.render(
                ctx.profile.template("constants"),
                {
                    "package": f"{base_package}.{package_suffix}",
                    "description": description,
                    "class_name": class_name,
                    "constants": _constant_lines(items, id_key),
                },
            ),
        )

    ctx.writer.write(
        java_root / "utils" / "crypto" / "GeneratedCryptoPolicies.java",
        ctx.engine.render(
            ctx.profile.template("constants"),
            {
                "package": f"{base_package}.utils.crypto",
                "description": "加解密方案元数据；仅包含 IR 中的配置引用，不包含配置值。",
                "class_name": "GeneratedCryptoPolicies",
                "constants": crypto_constants,
            },
        ),
    )

    # GeneratedCryptoBootstrap: hardcode schemeId -> tx mapping so CryptoConfig.resolve() works.
    bootstrap_registrations: list[str] = []
    for policy in ctx.ir.get("cryptography", {}).get("policies", []):
        tx_code = policy.get("transactionCode")
        scheme_id = policy.get("schemeId", "NONE")
        if tx_code and scheme_id and scheme_id != "NONE":
            bootstrap_registrations.append(
                f"        profile.putCryptoScheme({java_string(str(tx_code))}, "
                f"{java_string(str(scheme_id))});"
            )
    if not bootstrap_registrations:
        bootstrap_registrations.append("        // 当前 IR 未配置加解密策略")
    ctx.writer.write(
        java_root / "utils" / "crypto" / "GeneratedCryptoBootstrap.java",
        ctx.engine.render(
            "skeleton/utils_crypto_GeneratedCryptoBootstrap.java.tpl",
            {
                "package": f"{base_package}.utils.crypto",
                "region_profile_class": f"{base_package}.config.RegionProfile",
                "scheme_registrations": "\n".join(bootstrap_registrations),
            },
        ),
    )

    tx_lines: list[str] = []
    for tx in sorted(ctx.ir["transactions"], key=lambda item: item["transactionCode"]):
        tx_lines.append(
            f"    public static final String {java_constant(tx['transactionCode'])} = "
            f"{java_string(tx['transactionCode'])};"
        )
    ctx.writer.write(
        java_root / "constent" / "TransactionCodes.java",
        ctx.engine.render(
            ctx.profile.template("constants"),
            {
                "package": f"{base_package}.constent",
                "description": "IR 交易码清单。",
                "class_name": "TransactionCodes",
                "constants": "\n".join(tx_lines),
            },
        ),
    )
    ctx.writer.write(
        java_root / "constent" / "GeneratedTransactions.java",
        ctx.engine.render(
            ctx.profile.template("constants"),
            {
                "package": f"{base_package}.constent",
                "description": "IR 交易清单元数据，包含交易码、交易名称和入口类型。",
                "class_name": "GeneratedTransactions",
                "constants": _constant_lines(ctx.ir["transactions"], "transactionCode"),
            },
        ),
    )

    ctx.writer.write(
        java_root / "esb" / "DownstreamClient.java",
        ctx.engine.render(
            ctx.profile.template("downstream"),
            {"package": f"{base_package}.esb"},
        ),
    )

    code_tables = sorted(
        referenced_code_tables(ctx.ir), key=lambda item: item["codeSetId"]
    )
    if code_tables:
        enum_constants: set[str] = set()
        enum_entries: list[str] = []
        value_count = sum(len(table["values"]) for table in code_tables)
        index = 0
        for table in code_tables:
            for value in table["values"]:
                index += 1
                suffix = "," if index < value_count else ";"
                constant = code_constant(
                    table["dimensionName"],
                    value["code"],
                    value["meaning"],
                    enum_constants,
                )
                enum_entries.append(
                    f"    {constant}({java_string(table['dimensionName'])}, "
                    f"{java_string(value['code'])}, "
                    f"{java_string(value['meaning'])}){suffix}"
                )
        enum_path = java_root / "utils" / "codes" / "GeneratedCodeEnum.java"
        ctx.writer.write(
            enum_path,
            ctx.engine.render(
                "code-enum.java.tpl",
                {
                    "package": f"{base_package}.utils.codes",
                    "class_name": "GeneratedCodeEnum",
                    "entries": "\n".join(enum_entries),
                    "metadata": java_string(canonical_json(code_tables)),
                },
            ),
        )
        constants_lines: list[str] = []
        constant_names: set[str] = set()
        for table in code_tables:
            metadata_name = _unique_constant(
                f"{table['dimensionName']}_METADATA", constant_names
            )
            constants_lines.append(
                f"    /** {java_comment(table['dimensionDescription'])} 码表元数据。 */"
            )
            constants_lines.append(
                f"    public static final String {metadata_name} = "
                f"{java_string(canonical_json(table))};"
            )
            for value in table["values"]:
                enum_name = code_constant(
                    table["dimensionName"], value["code"], value["meaning"]
                )
                constant_name = _unique_constant(
                    enum_name, constant_names
                )
                constants_lines.append(
                    f"    /** {java_comment(value['meaning'])} */"
                )
                constants_lines.append(
                    f"    public static final String {constant_name} = "
                    f"{java_string(value['code'])};"
                )
        constants_path = java_root / "constent" / "GeneratedCodeConstants.java"
        ctx.writer.write(
            constants_path,
            ctx.engine.render(
                ctx.profile.template("constants"),
                {
                    "package": f"{base_package}.constent",
                    "description": "IR 码表统一常量。",
                    "class_name": "GeneratedCodeConstants",
                    "constants": "\n".join(constants_lines),
                },
            ),
        )
        for table in code_tables:
            ctx.manifest["codeTables"].append(
                {
                    "codeSetId": table["codeSetId"],
                    "className": "GeneratedCodeEnum",
                    "source": str(enum_path.relative_to(ctx.output_dir)),
                    "constantsSource": str(
                        constants_path.relative_to(ctx.output_dir)
                    ),
                    "table": table,
                }
            )
    ctx.manifest["adaptationSeams"] = decisions["adaptationSeams"]


def _write_db_module(ctx: GenerationContext) -> None:
    project = ctx.project
    module = project["modules"]["db"]
    base_package = project["basePackage"]
    path = (
        ctx.output_dir
        / module
        / "src/main/java"
        / package_path(base_package)
        / "db"
        / "PersistencePlans.java"
    )
    plans = ctx.ir["generationDecisions"]["persistencePlans"]
    ctx.writer.write(
        path,
        ctx.engine.render(
            ctx.profile.template("constants"),
            {
                "package": f"{base_package}.db",
                "description": "IR 持久化决策；不推测表、字段或 SQL。",
                "class_name": "PersistencePlans",
                "constants": _constant_lines(plans, "transactionCode"),
            },
        ),
    )
    ctx.manifest["persistencePlans"] = plans


#: Service-impl resource file contents (parameterization-free, plain text).
_APPLICATION_PROPERTIES_CONTENT = """\
# 通用配置占位。地区差异由配置中心装载为 RegionProfile。
adapter.profile.source=${ADAPTER_PROFILE_SOURCE:}
adapter.crypto.global-enabled=${ADAPTER_CRYPTO_GLOBAL_ENABLED:false}
adapter.socket.enabled=${ADAPTER_SOCKET_ENABLED:false}
"""

_LOG4J2_CONTENT = """\
<?xml version="1.0" encoding="UTF-8"?>
<Configuration status="WARN">
    <!-- TODO(接入): 按行内日志规范配置 Appender、脱敏和归档策略。 -->
    <Appenders/>
    <Loggers/>
</Configuration>
"""

_MYBATIS_CONFIG_CONTENT = """\
<?xml version="1.0" encoding="UTF-8"?>
<configuration>
    <!-- TODO(接入): 配置行内数据源、插件、类型处理器和 Mapper 扫描。 -->
</configuration>
"""

_JOB_XML_CONTENT = """\
<?xml version="1.0" encoding="UTF-8"?>
<jobs>
    <!-- TODO(接入): 使用批准的分布式任务框架注册任务。 -->
</jobs>
"""

_APP_CTX_DUBBO_CONTENT = """\
<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans https://www.springframework.org/schema/beans/spring-beans.xsd">
    <!-- TODO(接入): 使用批准的 Dubbo 版本暴露 service-api 契约。 -->
</beans>
"""

_DB_GENERATOR_CONFIG_CONTENT = """\
<?xml version="1.0" encoding="UTF-8"?>
<generatorConfiguration>
    <!-- TODO(接入): 填写行内数据源、目标 schema、表名和生成包。 -->
</generatorConfiguration>
"""

#: Skeleton inventory and IR-driven trimming are defined in
#: :mod:`ir_engine.skeleton` so generation and validation share one source.
_SKELETON_IMPL_JAVA_FILES = skeleton.IMPL_JAVA_FILES
_SKELETON_DB_JAVA_FILES = skeleton.DB_JAVA_FILES


def _socket_skeleton_values(ctx: GenerationContext) -> dict[str, str]:
    """Render socket assembly snippets from IR communications/artifacts.

    ``string.Template`` cannot loop over transactions, so the generator passes
    pre-rendered Java fragments to the skeleton templates. This keeps the
    generated ``SocketConstruct``/``ApplicationConstruct`` aligned with the
    actual transaction list instead of the removed ExampleQuery sample.
    """
    ir = ctx.ir
    artifacts = {
        item["transactionCode"]: item
        for item in ir["generationDecisions"]["artifactNames"]
    }
    communications = [
        item
        for item in (ir.get("communications") or [])
        if isinstance(item, dict) and item.get("entryType") == "SOCKET"
    ]
    communications.sort(
        key=lambda item: str(
            item.get("transactionCodes") or item.get("transactionCode") or ""
        )
    )

    imports: list[str] = []
    registrations: list[str] = []
    spring_registrations: list[str] = []
    for communication in communications:
        raw_codes = communication.get("transactionCodes")
        if isinstance(raw_codes, list):
            transaction_codes = [str(item) for item in raw_codes if item]
        else:
            transaction_codes = [str(communication.get("transactionCode", ""))]
        for transaction_code in transaction_codes:
            artifact = artifacts.get(transaction_code)
            if not artifact:
                continue
            base_package = ctx.project["basePackage"]
            request_class = artifact["requestClassName"]
            response_class = artifact["responseClassName"]
            interact_class = artifact["interactClassName"]
            manager_class = artifact["managerClassName"]
            entry_class = artifact.get("entryClassName") or (
                artifact["classBaseName"] + "SocketHandler"
            )
            api_method = artifact["apiMethodName"]
            variable = (
                artifact["classBaseName"][:1].lower()
                + artifact["classBaseName"][1:]
                + "SocketHandler"
            )
            imports.extend(
                [
                    f"import {base_package}.in.{request_class};",
                    f"import {base_package}.out.{response_class};",
                    f"import {base_package}.impl.{interact_class};",
                    f"import {base_package}.manager.{manager_class};",
                    f"import {base_package}.socket.{entry_class};",
                ]
            )
            registration_lines = [
                f"        final {entry_class} {variable} = new {entry_class}(",
                f"                new {interact_class}(new {manager_class}()));",
                f"        router.register({java_string(transaction_code)}, new TransactionHandler() {{",
                "            @Override",
                "            public TransportResponse handle(TransportRequest request) {",
                f"                {request_class} body = envelopeCodec.decode(request.getBody(), {request_class}.class);",
                f"                {response_class} response = {variable}.{api_method}(body);",
                f"                return new TransportResponse(null, envelopeCodec.encode(response, {java_string(transaction_code)}));",
                "            }",
                "        });",
            ]
            registrations.extend(registration_lines)
            spring_registration_lines = list(registration_lines)
            spring_registration_lines[1] = (
                f"                applicationContext.getBean({interact_class}.class));"
            )
            spring_registrations.extend(spring_registration_lines)

    socket = communications[0].get("socket") if communications else {}
    if not isinstance(socket, dict):
        socket = {}

    def _as_int(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    header_bytes = _as_int(socket.get("headerBytes"), 16)
    length_bytes = _as_int(
        socket.get("lengthHeaderBytes") or socket.get("lengthBytes"), 4
    )
    byte_order = str(socket.get("byteOrder") or "BIG_ENDIAN")
    length_includes_header = bool(socket.get("lengthIncludesHeader"))
    connection_mode = str(socket.get("connectionMode") or "SHORT")
    timeout_seconds = _as_int(socket.get("timeoutSeconds"), 30)
    node_number = str(socket.get("nodeNumber") or "")
    node_number_bytes = _as_int(socket.get("nodeNumberBytes"), 6)
    transaction_type_bytes = _as_int(socket.get("transactionTypeBytes"), 1)
    transaction_code_bytes = _as_int(socket.get("transactionCodeBytes"), 7)
    reserved_bytes = _as_int(socket.get("reservedBytes"), 2)
    max_frame_bytes = _as_int(socket.get("maxFrameBytes"), 16 * 1024 * 1024)
    sign_on_codes = socket.get("signOnTransactionCodes") or ["BDC001"]
    if not isinstance(sign_on_codes, list):
        sign_on_codes = ["BDC001"]
    sign_on_codes_java = "java.util.Arrays.asList(" + ", ".join(
        java_string(str(code)) for code in sign_on_codes
    ) + ")"

    first = communications[0] if communications else {}
    message_format = str(first.get("messageFormat") or "JSON")
    charset = str(first.get("characterEncoding") or "UTF-8")
    base_start_lines = [
        "        RegionProfile profile = new RegionProfile();",
        f"        profile.setRegionId({java_string('default')});",
        f"        profile.setCharset({java_string(charset)});",
        f"        profile.setMessageFormat({java_string(message_format)});",
        '        profile.setDownstreamAddress(System.getProperty("adapter.downstream.address", ""));',
        "        GeneratedCryptoBootstrap.initialize(profile);",
        "        RegionProfileRegistry registry = new InMemoryRegionProfileRegistry().register(profile);",
    ]
    if communications:
        start_block = "\n".join(
            base_start_lines
            + [
                "        MessageCodecRegistry codecs = new MessageCodecRegistry()",
                "                .register(new JsonMessageCodec())",
                "                .register(new XmlMessageCodec());",
                "        SocketGatewayServer gateway = new SocketConstruct().gateway(",
                f"                {java_string('default')}, registry,",
                "                codecs.resolve(profile.getMessageFormat()),",
                '                System.getProperty("adapter.socket.node-number", ""));',
                "        int port = Integer.parseInt(",
                '                System.getProperty("adapter.socket.port", "9000"));',
                "        new SocketServer(gateway, port).start();",
            ]
        )
        base_package = ctx.project["basePackage"]
        socket_config_imports = "\n".join(
            [
                f"import {base_package}.socket.SocketGatewayServer;",
                f"import {base_package}.socket.SocketServer;",
                f"import {base_package}.utils.JsonMessageCodec;",
                f"import {base_package}.utils.MessageCodecRegistry;",
                f"import {base_package}.utils.XmlMessageCodec;",
            ]
        ) + "\n"
        socket_config_imports_spring = "\n".join(
            [
                f"import {base_package}.socket.SocketGatewayServer;",
                f"import {base_package}.utils.JsonMessageCodec;",
                f"import {base_package}.utils.MessageCodec;",
                f"import {base_package}.utils.MessageCodecRegistry;",
                f"import {base_package}.utils.XmlMessageCodec;",
                "import org.springframework.context.ApplicationContext;",
            ]
        ) + "\n"
        socket_config_beans = """
    @Bean
    public MessageCodec envelopeCodec(RegionProfile profile) {
        MessageCodecRegistry codecs = new MessageCodecRegistry()
                .register(new JsonMessageCodec())
                .register(new XmlMessageCodec());
        return codecs.resolve(profile.getMessageFormat());
    }

    @Bean
    public SocketGatewayServer socketGatewayServer(
            RegionProfile profile,
            RegionProfileRegistry registry,
            MessageCodec envelopeCodec,
            ApplicationContext applicationContext,
            @Value("${adapter.socket.node-number:}") String nodeNumber) {
        return new SocketConstruct().gateway(
                profile.getRegionId(), registry, envelopeCodec,
                applicationContext, nodeNumber);
    }
"""
    else:
        start_block = "\n".join(
            base_start_lines + ["        // 当前 IR 未声明 SOCKET 入口。"]
        )
        socket_config_imports = ""
        socket_config_imports_spring = ""
        socket_config_beans = ""

    return {
        "fixed_length_bytes": str(length_bytes),
        "header_bytes": str(header_bytes),
        "length_bytes": str(length_bytes),
        "frame_prefix_bytes": str(header_bytes + length_bytes),
        "byte_order_big": "true" if byte_order == "BIG_ENDIAN" else "false",
        "length_includes_header": "true" if length_includes_header else "false",
        "connection_mode": connection_mode,
        "timeout_seconds": str(timeout_seconds),
        "node_number": java_string(node_number),
        "node_number_bytes": str(node_number_bytes),
        "transaction_type_bytes": str(transaction_type_bytes),
        "transaction_code_bytes": str(transaction_code_bytes),
        "reserved_bytes": str(reserved_bytes),
        "max_frame_bytes": str(max_frame_bytes),
        "sign_on_codes_java": sign_on_codes_java,
        "socket_imports": "\n".join(imports),
        "socket_registrations": "\n".join(registrations),
        "socket_registrations_spring": "\n".join(spring_registrations),
        "socket_config_imports": socket_config_imports,
        "socket_config_imports_spring": socket_config_imports_spring,
        "socket_config_beans": socket_config_beans,
        "socket_start_block": start_block,
    }


def _write_skeleton_infrastructure(ctx: GenerationContext) -> list[str]:
    """Emit the three-module skeleton infrastructure (boot, config, esb, excep,
    filter, impl, job, manager, socket, utils, ws/cxf, plus db and resources).

    All files are fully managed (``merge=False``); only ``base_package`` is
    parameterized so regeneration is byte-stable. Files are written during
    the EMIT phase so they refresh on re-generation.
    """
    project = ctx.project
    base_package = project["basePackage"]
    modules = project["modules"]
    impl_module = modules["impl"]
    db_module = modules["db"]
    impl_java_root = (
        ctx.output_dir / impl_module / "src/main/java" / package_path(base_package)
    )
    impl_resources = ctx.output_dir / impl_module / "src/main/resources"
    db_java_root = (
        ctx.output_dir / db_module / "src/main/java" / package_path(base_package)
    )
    db_resources_dir = ctx.output_dir / db_module / "src/main/resources"

    written: list[str] = []
    socket_values = _socket_skeleton_values(ctx)

    for template_name, relative_posix, package_suffix in _SKELETON_IMPL_JAVA_FILES:
        if not skeleton.impl_java_file_enabled(relative_posix, ctx.ir):
            continue
        target = impl_java_root / Path(*relative_posix.split("/"))
        values = {
            "base_package": base_package,
            "package": f"{base_package}.{package_suffix}",
        }
        values.update(socket_values)
        ctx.writer.write(target, ctx.engine.render(template_name, values))
        written.append(target.relative_to(ctx.output_dir).as_posix())

    impl_resource_contents = {
        "application.properties": _APPLICATION_PROPERTIES_CONTENT,
        "log4j2.xml": _LOG4J2_CONTENT,
        "mybatis-config.xml": _MYBATIS_CONFIG_CONTENT,
        "job.xml": _JOB_XML_CONTENT,
        "appCtxProvider-dubbo.xml": _APP_CTX_DUBBO_CONTENT,
    }
    for name, content in ctx.profile.scaffold_resource_overrides(
        ir=ctx.ir, project=ctx.project
    ).items():
        if content is None:
            impl_resource_contents.pop(name, None)
        else:
            impl_resource_contents[name] = content
    for name, content in impl_resource_contents.items():
        target = impl_resources / name
        ctx.writer.write(target, content)
        written.append(target.relative_to(ctx.output_dir).as_posix())

    for template_name, relative_posix, package_suffix in _SKELETON_DB_JAVA_FILES:
        if not skeleton.db_java_file_enabled(relative_posix, ctx.ir):
            continue
        target = db_java_root / Path(*relative_posix.split("/"))
        ctx.writer.write(
            target,
            ctx.engine.render(
                template_name,
                {
                    "base_package": base_package,
                    "package": f"{base_package}.{package_suffix}",
                },
            ),
        )
        written.append(target.relative_to(ctx.output_dir).as_posix())

    generator_config_target = db_resources_dir / "generatorConfig.xml"
    ctx.writer.write(generator_config_target, _DB_GENERATOR_CONFIG_CONTENT)
    written.append(generator_config_target.relative_to(ctx.output_dir).as_posix())

    if skeleton.db_mapper_resource_enabled(ctx.ir):
        mapper_xml_target = (
            db_resources_dir
            / package_path(base_package)
            / "db2"
            / "mapper"
            / "AdapterRecordMapper.xml"
        )
        ctx.writer.write(
            mapper_xml_target,
            ctx.engine.render(
                "skeleton/db_AdapterRecordMapper.xml.tpl",
                {"base_package": base_package},
            ),
        )
        written.append(mapper_xml_target.relative_to(ctx.output_dir).as_posix())

    return written


def _write_poms(ctx: GenerationContext) -> list[str]:
    """Write parent + module poms; return scaffold-owned relative paths."""
    project = ctx.project
    modules = project["modules"]
    owned: list[str] = []
    root_pom = ctx.output_dir / "pom.xml"
    ctx.writer.write(
        root_pom,
        ctx.engine.render(
            ctx.profile.template("root-pom"),
            {
                "group_id": project["basePackage"],
                "artifact_id": project["modulePrefix"],
                "api_module": modules["api"],
                "db_module": modules["db"],
                "impl_module": modules["impl"],
                "java_version": project["javaVersion"],
                "dependency_management": ctx.profile.dependency_management_xml(project),
            },
        ),
    )
    owned.append("pom.xml")
    for key in ("api", "db", "impl"):
        dependency_parts: list[str] = []
        if key == "impl":
            dependency_parts.extend(
                [
                    f"        <dependency><groupId>{project['basePackage']}</groupId>"
                    f"<artifactId>{modules['api']}</artifactId><version>${{project.version}}</version></dependency>",
                    f"        <dependency><groupId>{project['basePackage']}</groupId>"
                    f"<artifactId>{modules['db']}</artifactId><version>${{project.version}}</version></dependency>",
                ]
            )
        profile_dependencies = ctx.profile.module_dependency_xml(
            key, project, ir=ctx.ir
        )
        if profile_dependencies:
            dependency_parts.append(profile_dependencies)
        dependencies = (
            "    <dependencies>\n" + "\n".join(dependency_parts) + "\n    </dependencies>"
            if dependency_parts
            else ""
        )
        module_pom = ctx.output_dir / modules[key] / "pom.xml"
        ctx.writer.write(
            module_pom,
            ctx.engine.render(
                ctx.profile.template("module-pom"),
                {
                    "group_id": project["basePackage"],
                    "parent_artifact": project["modulePrefix"],
                    "artifact_id": modules[key],
                    "dependencies": dependencies,
                    "build_plugins": ctx.profile.module_build_xml(key, project),
                },
            ),
        )
        owned.append(f"{modules[key]}/pom.xml")
    return owned


def _write_readme(ctx: GenerationContext) -> None:
    project = ctx.project
    modules = project["modules"]
    content = f"""# Generated Interface Adapter Skeleton

This project was generated deterministically from a validated IR. No LLM or
network API participates in generation.

Emitter profile: `{ctx.profile.name}` (template pack `{TEMPLATE_PACK_VERSION}`).

## Modules

- `{modules['api']}`: API contracts and transaction DTOs.
- `{modules['db']}`: persistence decisions only; no inferred tables or SQL.
- `{modules['impl']}`: controller, impl, manager, utils, esb, and configuration
  layers. SOCKET transport classes are generated only when the IR declares a
  SOCKET entry.

Business methods declared by `businessStubs` contain only `TODO(人工业务)`
inside a managed anchor region (`ir-engine:managed:start/end`); code outside
managed regions and files matched by `{IGNORE_FILE}` survive regeneration.

Crypto and regional configuration sources contain reference names only.
"""
    if ctx.profile.name == "spring-boot":
        content += f"""
## Run (Spring Boot 2.7 / JDK 8)

```bash
mvn -o clean package
java -jar {modules['impl']}/target/{modules['impl']}-1.0.0-SNAPSHOT.jar
```

Configuration: `{modules['impl']}/src/main/resources/application.yml` (`adapter.*`).
`spring.main.web-application-type` follows the IR entry types (`none` for a
SOCKET-only adapter, `servlet` otherwise).

Pending integration: `CryptoPrimitives` implementation, the downstream ESB client,
and every `TODO(人工业务)` stub.
"""
    ctx.writer.write(ctx.output_dir / "README.md", content)


def _new_manifest(ir: dict[str, Any], profile: EmitterProfile, override_dirs: Sequence[Path]) -> dict[str, Any]:
    project = ir["generationDecisions"]["project"]
    return {
        "generatorVersion": __version__,
        "templatePackVersion": TEMPLATE_PACK_VERSION,
        "emitterProfile": profile.name,
        "templateOverrides": [str(item) for item in override_dirs],
        "irVersion": ir["irVersion"],
        "irSha256": canonical_ir_hash(ir),
        "basePackage": project["basePackage"],
        "modules": project["modules"],
        "transactions": [],
        "businessStubs": [],
        "codeTables": [],
        "adaptationSeams": [],
        "persistencePlans": [],
        "skippedFiles": [],
        "postProcess": {"formatter": None, "applied": False, "reason": "not configured"},
        "templatePackMigration": None,
    }


def _finalize_manifest(ctx: GenerationContext) -> dict[str, Any]:
    manifest = ctx.manifest
    manifest["transactions"].sort(key=lambda item: item["transactionCode"])
    manifest["businessStubs"].sort(key=lambda item: item["stubId"])
    manifest["codeTables"].sort(key=lambda item: item["codeSetId"])
    manifest["skippedFiles"] = sorted(ctx.writer.skipped_paths)
    manifest["files"] = {
        path.relative_to(ctx.output_dir).as_posix(): sha256_file(path)
        for path in sorted(ctx.output_dir.rglob("*"))
        if path.is_file()
        and path.name not in {MANIFEST_NAME, OUTPUT_MARKER}
        and not ctx.writer.is_ignored(path)
    }
    write_text(
        ctx.output_dir / MANIFEST_NAME,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return manifest


def _load_validated_ir(
    ir_path: Path, schema_path: Path
) -> dict[str, Any]:
    ir = validate_and_load_ir(ir_path, schema_path.resolve())
    require_java_field_names(ir)
    _validate_generation_contract(ir)
    return ir


def _resolve_profile(
    ir: dict[str, Any], profile: str | EmitterProfile | None
) -> EmitterProfile:
    if isinstance(profile, EmitterProfile):
        return profile
    if profile is not None:
        return get_profile(profile)
    ir_profile = ir.get("generationDecisions", {}).get(
        "emitterProfile", DEFAULT_PROFILE_NAME
    )
    # 显式 profile 优先；默认 plain-java，HTTP 的 spring-boot 由决策阶段写入。
    return get_profile(ir_profile)


def _run_post_process(
    ctx: GenerationContext,
    emitted_java: list[Path],
    post_processor: Callable[[Path, list[Path]], None] | None,
    formatter_argv: Sequence[str] | None,
) -> None:
    report: dict[str, Any] = {
        "formatter": None,
        "applied": False,
        "reason": "not configured",
        "fileCount": 0,
    }
    if post_processor is not None:
        post_processor(ctx.output_dir, emitted_java)
        report.update(
            formatter="callable",
            applied=True,
            reason=None,
            fileCount=len(emitted_java),
        )
    else:
        argv = list(formatter_argv) if formatter_argv else (
            ctx.profile.formatter_command() or []
        )
        if argv:
            report["formatter"] = argv[0]
            executable = shutil.which(argv[0])
            if executable is None:
                report["reason"] = "executable not found on PATH"
            elif not emitted_java:
                report["reason"] = "no emitted java files"
            else:
                completed = subprocess.run(
                    [executable, *argv[1:], *[str(p) for p in emitted_java]],
                    cwd=ctx.output_dir,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    capture_output=True,
                    check=False,
                )
                if completed.returncode == 0:
                    report.update(applied=True, reason=None, fileCount=len(emitted_java))
                else:
                    report["reason"] = (
                        completed.stderr.strip() or completed.stdout.strip() or "formatter failed"
                    )
    ctx.manifest["postProcess"] = report


# ---------------------------------------------------------------------------
# Public phase API
# ---------------------------------------------------------------------------


def scaffold_project(
    ir_path: Path,
    output_dir: Path,
    schema_path: Path = DEFAULT_SCHEMA,
    *,
    clean: bool = False,
    profile: str | EmitterProfile | None = None,
    template_dirs: Iterable[Path] = (),
) -> dict[str, Any]:
    """Create the one-time project shell. Idempotent on existing scaffolds."""
    ir_path = ir_path.resolve()
    output_dir = output_dir.resolve()
    ir = _load_validated_ir(ir_path, schema_path)
    emitter = _resolve_profile(ir, profile)
    override_dirs = tuple(Path(item) for item in template_dirs)
    engine = TemplateEngine(
        override_dirs=override_dirs, profile_subdir=emitter.template_subdir
    )

    existing = (output_dir / SCAFFOLD_MANIFEST).is_file()
    if existing:
        scaffold = json.loads(
            (output_dir / SCAFFOLD_MANIFEST).read_text(encoding="utf-8")
        )
        if scaffold.get("emitterProfile") != emitter.name:
            raise ValueError(
                f"existing scaffold uses profile {scaffold.get('emitterProfile')!r}, "
                f"refusing to scaffold with {emitter.name!r}"
            )
        # P3: 模板包/生成器版本升级时刷新脚手架元数据（文件内容由随后 emit 重放）。
        if (
            scaffold.get("templatePackVersion") != TEMPLATE_PACK_VERSION
            or scaffold.get("generatorVersion") != __version__
        ):
            scaffold["templatePackVersion"] = TEMPLATE_PACK_VERSION
            scaffold["generatorVersion"] = __version__
            write_text(
                output_dir / SCAFFOLD_MANIFEST,
                json.dumps(scaffold, ensure_ascii=False, indent=2, sort_keys=True),
            )
        return scaffold

    _prepare_scaffold_dir(output_dir, clean)
    rules = IgnoreRules.load(output_dir)
    writer = ProjectWriter(output_dir, rules)
    ctx = GenerationContext(
        output_dir=output_dir,
        ir=ir,
        manifest={},
        profile=emitter,
        engine=engine,
        writer=writer,
    )
    ensure_ignore_file(output_dir)
    pom_files = _write_poms(ctx)
    _write_readme(ctx)

    project = ir["generationDecisions"]["project"]
    scaffold_manifest = {
        "scaffoldVersion": 1,
        "generatorVersion": __version__,
        "templatePackVersion": TEMPLATE_PACK_VERSION,
        "emitterProfile": emitter.name,
        "templateOverrides": [str(item) for item in override_dirs],
        "basePackage": project["basePackage"],
        "modulePrefix": project["modulePrefix"],
        "modules": project["modules"],
        "files": sorted(
            set(
                pom_files
                + ["README.md", IGNORE_FILE, OUTPUT_MARKER, SCAFFOLD_MANIFEST]
            )
        ),
    }
    write_text(
        output_dir / SCAFFOLD_MANIFEST,
        json.dumps(scaffold_manifest, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return scaffold_manifest


def emit_project(
    ir_path: Path,
    output_dir: Path,
    schema_path: Path = DEFAULT_SCHEMA,
    *,
    profile: str | EmitterProfile | None = None,
    template_dirs: Iterable[Path] = (),
    post_processor: Callable[[Path, list[Path]], None] | None = None,
    formatter_argv: Sequence[str] | None = None,
) -> dict[str, Any]:
    """(Re)write all IR-driven artifacts into a scaffolded project."""
    ir_path = ir_path.resolve()
    output_dir = output_dir.resolve()
    ir = _load_validated_ir(ir_path, schema_path)
    override_dirs = tuple(Path(item) for item in template_dirs)

    scaffold_path = output_dir / SCAFFOLD_MANIFEST
    if not scaffold_path.is_file():
        raise FileNotFoundError(
            f"scaffold manifest missing in {output_dir}; run scaffold first"
        )
    scaffold = json.loads(scaffold_path.read_text(encoding="utf-8"))
    # 未显式指定 profile 时，沿用既有脚手架记录的 profile（升级/重放场景）。
    effective_profile = profile or scaffold.get("emitterProfile")
    emitter = _resolve_profile(ir, effective_profile)
    project = ir["generationDecisions"]["project"]
    if scaffold.get("emitterProfile") != emitter.name:
        raise ValueError(
            f"scaffold profile {scaffold.get('emitterProfile')!r} does not match "
            f"requested profile {emitter.name!r}"
        )
    if scaffold.get("basePackage") != project["basePackage"]:
        raise ValueError("scaffold basePackage does not match IR")
    if scaffold.get("modules") != project["modules"]:
        raise ValueError("scaffold modules do not match IR")

    rules = IgnoreRules.load(output_dir)
    _assert_scaffolded(output_dir)
    # 记录上一次 emit 拥有的文件；本次发射完成后再清理孤儿，
    # 这样 manager 等带托管锚点的文件才能在写入时读到旧内容做合并。
    previous_manifest = _previous_generation_manifest(output_dir)
    protected = _scaffold_files(output_dir)
    previous_emitted = {
        str(relative).replace("\\", "/")
        for relative in previous_manifest.get("files", {})
        if str(relative).replace("\\", "/") not in protected
    }
    engine = TemplateEngine(
        override_dirs=override_dirs, profile_subdir=emitter.template_subdir
    )
    manifest = _new_manifest(ir, emitter, override_dirs)
    previous_pack = previous_manifest.get("templatePackVersion")
    if previous_pack is not None and previous_pack != TEMPLATE_PACK_VERSION:
        manifest["templatePackMigration"] = {
            "from": previous_pack,
            "to": TEMPLATE_PACK_VERSION,
        }
    writer = ProjectWriter(output_dir, rules)
    ctx = GenerationContext(
        output_dir=output_dir,
        ir=ir,
        manifest=manifest,
        profile=emitter,
        engine=engine,
        writer=writer,
    )
    _write_api_module(ctx)
    _write_impl_transactions(ctx)
    _write_metadata_layers(ctx)
    _write_skeleton_infrastructure(ctx)
    _write_db_module(ctx)

    _remove_orphan_files(
        output_dir, previous_emitted, set(writer.emitted_paths), rules
    )

    emitted_java = [
        output_dir / outcome.path
        for outcome in writer.outcomes
        if outcome.status != "ignored" and outcome.path.endswith(".java")
    ]
    _run_post_process(ctx, emitted_java, post_processor, formatter_argv)
    return _finalize_manifest(ctx)


def _log_generation_finished(
    manifest: dict[str, Any],
    output_dir: Path,
    phase: str,
    started: float,
) -> None:
    files = manifest.get("files", {})
    LOGGER.info(
        "节点④生成完成 phase=%s outputDir=%s files=%d profile=%s transactions=%d "
        "codeTables=%d seams=%d durationMs=%.1f",
        phase,
        output_dir,
        len(files) if isinstance(files, dict) else "-",
        manifest.get("emitterProfile", "plain-java"),
        len(manifest.get("transactions", [])),
        len(manifest.get("codeTables", [])),
        len(manifest.get("adaptationSeams", [])),
        (time.perf_counter() - started) * 1000,
    )


def generate_project(
    ir_path: Path,
    output_dir: Path,
    schema_path: Path = DEFAULT_SCHEMA,
    *,
    clean: bool = False,
    profile: str | EmitterProfile | None = None,
    template_dirs: Iterable[Path] = (),
    post_processor: Callable[[Path, list[Path]], None] | None = None,
    formatter_argv: Sequence[str] | None = None,
    phase: str = "all",
) -> dict[str, Any]:
    """Generate (or regenerate) a project.

    phase:
      - ``scaffold``: project shell only (idempotent);
      - ``emit``: IR artifacts into an existing scaffold (repeatable);
      - ``upgrade``: alias of emit emphasising template-pack upgrade;
      - ``all`` (default): scaffold if needed then emit.
    """
    if phase not in {"all", "scaffold", "emit", "upgrade"}:
        raise ValueError(f"unknown phase: {phase}")
    ir_path = ir_path.resolve()
    output_dir = output_dir.resolve()
    started = time.perf_counter()
    LOGGER.info(
        "节点④生成开始 ir=%s outputDir=%s phase=%s clean=%s profileRequested=%s templateDirs=%s",
        ir_path,
        output_dir,
        phase,
        clean,
        profile if isinstance(profile, str) else getattr(profile, "name", profile),
        template_dirs,
    )

    if phase == "scaffold":
        manifest = scaffold_project(
            ir_path,
            output_dir,
            schema_path,
            clean=clean,
            profile=profile,
            template_dirs=template_dirs,
        )
        _log_generation_finished(manifest, output_dir, phase, started)
        return manifest

    if phase in {"emit", "upgrade"}:
        manifest = emit_project(
            ir_path,
            output_dir,
            schema_path,
            profile=profile,
            template_dirs=template_dirs,
            post_processor=post_processor,
            formatter_argv=formatter_argv,
        )
        _log_generation_finished(manifest, output_dir, phase, started)
        return manifest

    # phase == "all"
    scaffold_project(
        ir_path,
        output_dir,
        schema_path,
        clean=clean,
        profile=profile,
        template_dirs=template_dirs,
    )
    manifest = emit_project(
        ir_path,
        output_dir,
        schema_path,
        profile=profile,
        template_dirs=template_dirs,
        post_processor=post_processor,
        formatter_argv=formatter_argv,
    )
    _log_generation_finished(manifest, output_dir, phase, started)
    return manifest


def upgrade_project(
    ir_path: Path,
    output_dir: Path,
    schema_path: Path = DEFAULT_SCHEMA,
    *,
    profile: str | EmitterProfile | None = None,
    template_dirs: Iterable[Path] = (),
) -> dict[str, Any]:
    """Re-emit into an existing project and report per-file change status."""
    output_dir = output_dir.resolve()
    previous_files: dict[str, str] = {}
    manifest_path = output_dir / MANIFEST_NAME
    if manifest_path.is_file():
        previous_files = json.loads(manifest_path.read_text(encoding="utf-8")).get(
            "files", {}
        )
    manifest = generate_project(
        ir_path,
        output_dir,
        schema_path,
        phase="upgrade",
        profile=profile,
        template_dirs=template_dirs,
    )
    changes = {"added": [], "modified": [], "unchanged": [], "removed": []}
    current_files = manifest["files"]
    for relative, digest in current_files.items():
        if relative not in previous_files:
            changes["added"].append(relative)
        elif previous_files[relative] != digest:
            changes["modified"].append(relative)
        else:
            changes["unchanged"].append(relative)
    for relative in previous_files:
        if relative not in current_files and relative != MANIFEST_NAME:
            changes["removed"].append(relative)
    for key in changes:
        changes[key].sort()
    manifest["upgrade"] = changes
    write_text(
        manifest_path,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="从已验证 IR 确定性生成 api/db/impl Java 骨架（不调用任何 AI）"
    )
    parser.add_argument("--ir", type=Path, required=True, help="输入 IR JSON")
    parser.add_argument("--output", type=Path, required=True, help="生成工程目录")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument(
        "--clean",
        action="store_true",
        help="仅清理带有本生成器标记的已有输出目录",
    )
    parser.add_argument(
        "--phase",
        choices=("all", "scaffold", "emit", "upgrade"),
        default="all",
        help="生成阶段：all=脚手架+产物（默认），scaffold=仅基线，emit=仅产物，upgrade=升级重放",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="发射 profile（默认读取 IR generationDecisions.emitterProfile）",
    )
    parser.add_argument(
        "--template-dir",
        type=Path,
        action="append",
        default=[],
        help="用户模板覆写目录，可重复传入（优先级高于内置模板）",
    )
    parser.add_argument(
        "--formatter-cmd",
        default=None,
        help="生成后格式化命令（如 'google-java-format --replace'），可执行文件不存在时跳过",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    formatter_argv = args.formatter_cmd.split() if args.formatter_cmd else None
    try:
        if args.phase == "upgrade":
            manifest = upgrade_project(
                args.ir,
                args.output,
                args.schema,
                profile=args.profile,
                template_dirs=args.template_dir,
            )
        else:
            manifest = generate_project(
                args.ir,
                args.output,
                args.schema,
                clean=args.clean,
                profile=args.profile,
                template_dirs=args.template_dir,
                formatter_argv=formatter_argv,
                phase=args.phase,
            )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"生成失败: {error}", file=sys.stderr)
        return 1
    print(
        f"生成完成: {args.output.resolve()} | "
        f"profile={manifest.get('emitterProfile', 'plain-java')} | "
        f"交易 {len(manifest.get('transactions', []))} | "
        f"码表 {len(manifest.get('codeTables', []))} | "
        f"seam {len(manifest.get('adaptationSeams', []))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
