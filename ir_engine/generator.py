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
import datetime as dt
import json
import logging
import os

import shutil
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ir_engine import __version__, selftest, skeleton, test_report
from ir_engine.common import (
    CONTRACT_CLASSES,
    DEFAULT_SCHEMA,
    IRValidationError,
    canonical_ir_hash,
    canonical_json,
    code_tables_for_generation,
    java_class_from_id,
    java_comment,
    java_constant,
    java_string,
    package_path,

    require_java_field_names,
    sha256_file,
    transaction_contract_class,
    upper_first,
    validate_and_load_ir,
    write_text,
)
from ir_engine.emitters import (
    DEFAULT_PROFILE_NAME,
    EmitterProfile,
    available_profiles,
    get_profile,
)
from ir_engine.code_enum import render_code_enum_source
from ir_engine.rendering import (
    RESULT_MESSAGE_FIELD_NAMES,
    RESULT_STATUS_FIELD_NAMES,
    accessor_lines,
    collect_type_imports,
    conditional_validation_method,
    field_default_literal,
    field_java_type,
    field_javadoc,
    fixed_length_pad_expression,
    has_conditional_rules,
    nested_dto_class_name,
    nested_key,
    response_initializer_lines,
)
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

#: 环境变量名：未显式传 --profile 时用于切换发射画像。
PROFILE_ENV_VAR = "ADAPTER_EMITTER_PROFILE"

#: Version of the built-in template pack; bumped when base templates change.
TEMPLATE_PACK_VERSION = "2"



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
        for item in code_tables_for_generation(ir)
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


_nested_key = nested_key
_collect_type_imports = collect_type_imports
_field_java_type = field_java_type
_field_javadoc = field_javadoc


def _render_dto(
    engine: TemplateEngine,
    profile: EmitterProfile,
    base_package: str,
    package_suffix: str,
    class_name: str,
    base_class_name: str,
    fields: list[dict[str, Any]],
    message_format: str = "JSON",
    _depth: int = 0,
    nested_outputs: dict[str, str] | None = None,
    root_element: str | None = None,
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
            inner_name = nested_dto_class_name(parent_class, f["name"])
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
    class_annotations, class_imports = profile.dto_class_annotations(
        message_format, class_name=root_element or class_name
    )
    imports.update(class_imports)
    field_rows: list[dict[str, Any]] = []

    for field in fields:
        java_type, type_imports = _field_java_type(
            field, nested_types=nested_types, owner_class=class_name
        )
        imports.update(type_imports)
        annotations, annotation_imports = profile.dto_field_annotations(
            field, message_format
        )
        imports.update(annotation_imports)
        name = field["name"]
        accessor = upper_first(name)
        declarations.append(_field_javadoc(field))
        declarations.extend(f"    {annotation}" for annotation in annotations)
        default_literal = field_default_literal(field)
        initializer = f" = {default_literal}" if default_literal else ""
        declarations.extend(
            [
                f"    private {java_type} {name}{initializer};",
                "",
            ]
        )
        pad_expression = fixed_length_pad_expression(
            field, java_type, f"{base_package}.utils.CommonUtil"
        )
        if pad_expression:
            imports.add(f"{base_package}.utils.CommonUtil")
        assignment = pad_expression or f"this.{name} = {name};"
        methods.extend(accessor_lines(java_type, name, assignment=assignment))
        field_rows.append(
            {
                "name": name,
                "accessor": accessor,
                "type": java_type,
                "required": bool(field.get("required")),
                "javadoc": _field_javadoc(field),
                "annotations": list(annotations),
                "initializer": initializer,
                "setter_body": assignment,
            }
        )

    validation_method = conditional_validation_method(fields)
    if validation_method:
        methods.append(validation_method + "\n")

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
                message_format=message_format,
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
                "validation_method": validation_method,
                "inner_classes": "",
            },
        )
    return engine.render(
        "nested-dto.java.tpl",
        {
            "package": f"{base_package}.{package_suffix}",
            "imports": import_block,
            "class_name": class_name,
            "class_annotations": "\n".join(class_annotations),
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


def _transaction_message_format(
    ir: dict[str, Any], transaction_code: str
) -> str:
    for item in ir.get("communications") or []:
        if not isinstance(item, dict):
            continue
        codes = item.get("transactionCodes")
        if isinstance(codes, list):
            matches = transaction_code in codes
        else:
            matches = item.get("transactionCode") == transaction_code
        if not matches:
            continue
        value = str(item.get("messageFormat") or "").upper()
        if value in {"JSON", "XML"}:
            return value
    return "JSON"


def _default_message_format(ir: dict[str, Any]) -> str:
    """Return the single message format shared by all communications."""
    formats = {
        str(item.get("messageFormat") or "").upper()
        for item in ir.get("communications") or []
        if isinstance(item, dict)
    } & {"JSON", "XML"}
    return formats.pop() if len(formats) == 1 else "JSON"


def _message_head_fields(ir: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Return the union of message-head fields declared by IR envelopes."""
    result: dict[str, list[dict[str, Any]]] = {"request": [], "response": []}
    seen: dict[str, set[str]] = {"request": set(), "response": set()}
    for envelope in ir.get("messageEnvelopes") or []:
        if not isinstance(envelope, dict):
            continue
        for scope, key in (
            ("request", "requestHeadFields"),
            ("response", "responseHeadFields"),
        ):
            for field in envelope.get(key) or []:
                if not isinstance(field, dict):
                    continue
                name = str(field.get("name") or "")
                if not name or name in seen[scope]:
                    continue
                seen[scope].add(name)
                result[scope].append(field)
    return result


def _render_message_base_class(
    engine: TemplateEngine,
    profile: EmitterProfile,
    base_package: str,
    package_suffix: str,
    class_name: str,
    fields: list[dict[str, Any]],
    message_format: str = "JSON",
    extends_class: str = "",
) -> str:
    """Render the message-head base class, empty when the IR has no envelope."""
    imports: set[str] = set()
    members: list[str] = []
    if extends_class:
        imports.add(extends_class)
    if fields:
        imports.update(_collect_type_imports(fields))
    for field in fields:
        java_type, type_imports = _field_java_type(
            field, nested_types={}, owner_class=class_name
        )
        imports.update(type_imports)
        # 报文头字段与交易 DTO 使用同一套注解（JSON 用 @JsonProperty、XML 用
        # @JacksonXmlProperty），保证报文头标签/键名与文档一致。
        annotations, annotation_imports = profile.dto_field_annotations(
            field, message_format
        )
        imports.update(annotation_imports)
        members.append(_field_javadoc(field))
        members.extend(f"    {annotation}" for annotation in annotations)
        members.extend([f"    private {java_type} {field['name']};", ""])
        members.extend(accessor_lines(java_type, field["name"]))
    import_block = "".join(f"import {item};\n" for item in sorted(imports))
    if import_block:
        import_block += "\n"
    description = (
        "公共报文头基类；字段来自 IR messageEnvelopes 的报文头字段表。"
        if fields
        else "公共报文基类；字段只允许由具体交易的 IR 字段表声明。"
    )
    return engine.render(
        profile.template("empty-class"),
        {
            "package": f"{base_package}.{package_suffix}.base",
            "class_name": class_name,
            "description": description,
            "imports_block": import_block,
            "members": "".join(f"{line}\n" for line in members),
            "extends_clause": (
                f" extends {extends_class.rsplit('.', 1)[-1]}"
                if extends_class
                else ""
            ),
        },
    )


def _write_api_module(ctx: GenerationContext) -> None:
    project = ctx.project
    module = project["modules"]["api"]
    base_package = project["basePackage"]
    java_root = ctx.output_dir / module / "src/main/java" / package_path(base_package)
    artifacts = ctx.ir["generationDecisions"]["artifactNames"]
    field_by_tx = {item["transactionCode"]: item for item in ctx.ir["fieldTables"]}
    transaction_by_code = {
        item["transactionCode"]: item for item in ctx.ir["transactions"]
    }

    head_fields = _message_head_fields(ctx.ir)
    head_message_format = _default_message_format(ctx.ir)
    request_base_class = ctx.profile.request_base_class
    response_base_class = ctx.profile.response_base_class
    for suffix, class_name, scope, extends_class in (
        (
            "in",
            request_base_class,
            "request",
            ctx.profile.request_base_extends,
        ),
        (
            "out",
            response_base_class,
            "response",
            ctx.profile.response_base_extends,
        ),
    ):
        path = java_root / suffix / "base" / f"{class_name}.java"
        ctx.writer.write(
            path,
            _render_message_base_class(
                ctx.engine,
                ctx.profile,
                base_package,
                suffix,
                class_name,
                head_fields[scope],
                head_message_format,
                extends_class,
            ),
        )

    contract_artifacts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for artifact in artifacts:
        contract_artifacts[artifact["apiContract"]].append(artifact)
        table = field_by_tx[artifact["transactionCode"]]
        message_format = _transaction_message_format(
            ctx.ir, artifact["transactionCode"]
        )
        request_path = java_root / "in" / f"{artifact['requestClassName']}.java"
        response_path = java_root / "out" / f"{artifact['responseClassName']}.java"
        request_nested: dict[str, str] = {}
        request_source = _render_dto(
            ctx.engine,
            ctx.profile,
            base_package,
            "in",
            artifact["requestClassName"],
            request_base_class,
            table["requestFields"],
            message_format,
            nested_outputs=request_nested,
            root_element=str(table.get("requestPayloadName") or "") or None,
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
            response_base_class,
            table["responseFields"],
            message_format,
            nested_outputs=response_nested,
            root_element=str(table.get("responsePayloadName") or "") or None,
        )
        ctx.writer.write(response_path, response_source)
        for inner_name, inner_source in response_nested.items():
            ctx.writer.write(java_root / "out" / f"{inner_name}.java", inner_source)

        ctx.manifest["transactions"].append(
            {
                **artifact,
                "identifierSource": str(
                    transaction_by_code.get(artifact["transactionCode"], {}).get(
                        "identifierSource"
                    )
                    or "TRANSACTION_CODE"
                ),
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
    sources = [table.get("responseFields") or [] for table in ctx.ir["fieldTables"]]
    # 报文头里的 RtnCode/RtnMessage 等结果字段同样要参与识别。
    sources.extend(
        envelope.get("responseHeadFields") or []
        for envelope in ctx.ir.get("messageEnvelopes") or []
        if isinstance(envelope, dict)
    )
    for fields in sources:
        for field in _iter_fields(fields):
            name = str(field.get("name") or "")
            folded = name.casefold()
            if status is None and folded in _ERROR_STATUS_NAMES:
                status = name
            if message is None and folded in _ERROR_MESSAGE_NAMES:
                message = name
    return status or "code", message or "message"


_INTERACT_STATUS_NAMES = RESULT_STATUS_FIELD_NAMES
_INTERACT_MESSAGE_NAMES = RESULT_MESSAGE_FIELD_NAMES
_INTERACT_STATUS_HINTS = ("状态码", "返回码", "返回代码", "响应码", "状态")
_INTERACT_MESSAGE_HINTS = ("响应说明", "返回信息", "错误信息", "错误描述", "说明", "信息")


def _interact_error_field(
    fields: list[dict[str, Any]],
    names: set[str],
    hints: tuple[str, ...],
) -> dict[str, Any] | None:
    for field in fields or []:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or "")
        description = str(field.get("description") or "")
        if name.casefold() in names or any(hint in description for hint in hints):
            return field
    return None


def _error_assignments(
    status_field: dict[str, Any] | None,
    message_field: dict[str, Any] | None,
    code_expression: str,
    message_expression: str,
) -> str:
    lines: list[str] = []
    if status_field is not None:
        target = str((status_field.get("type") or {}).get("targetType") or "").upper()
        if target == "STRING":
            lines.append(
                f"            response.set{upper_first(status_field['name'])}({code_expression});"
            )
    if message_field is not None:
        target = str((message_field.get("type") or {}).get("targetType") or "").upper()
        if target == "STRING":
            lines.append(
                f"            response.set{upper_first(message_field['name'])}({message_expression});"
            )
    return "\n".join(lines)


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
    ctx.writer.write(
        java_root / "utils" / "SensitiveLog.java",
        ctx.engine.render(
            "utils_SensitiveLog.java.tpl",
            {"package": f"{base_package}.utils"},
        ),
    )
    if ctx.profile.name == "spring-boot" and skeleton.has_any_crypto(ctx.ir):
        # HTTP 侧加解密统一交给传输层 Advice，控制器只处理明文。
        ctx.writer.write(
            java_root / "web" / "CryptoMessageAdvice.java",
            ctx.engine.render(
                ctx.profile.template("crypto-message-advice"),
                {"package": f"{base_package}.web", "base_package": base_package},
            ),
        )


def _is_minimal_skeleton(ctx: GenerationContext) -> bool:
    """SOCKET/XML 入口必须保留完整骨架，其余 hades 工程才裁剪。"""
    return ctx.profile.minimal_skeleton and not skeleton.requires_full_skeleton(
        ctx.ir
    )


def _write_impl_transactions(ctx: GenerationContext) -> None:
    decisions = ctx.ir["generationDecisions"]
    project = ctx.project
    module = project["modules"]["impl"]
    base_package = project["basePackage"]
    java_root = ctx.output_dir / module / "src/main/java" / package_path(base_package)
    transactions = {item["transactionCode"]: item for item in ctx.ir["transactions"]}
    field_by_tx = {
        item["transactionCode"]: item for item in ctx.ir["fieldTables"]
    }
    communications = {
        tx: binding
        for binding in ctx.ir["communications"]
        for tx in binding["transactionCodes"]
    }
    stubs = {item["transactionCode"]: item for item in decisions["businessStubs"]}
    manifest_transactions = {
        item["transactionCode"]: item for item in ctx.manifest["transactions"]
    }
    layered = ctx.profile.layered
    generation_code_tables = code_tables_for_generation(ctx.ir) if layered else []
    if layered and not _is_minimal_skeleton(ctx):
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
        if not layered:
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
            token_field = (
                _token_request_field(ctx, tx)
                if ctx.profile.token_support
                else None
            )
            has_token = ctx.profile.token_support and _has_token_field(ctx)
            initializers = response_initializer_lines(
                field_by_tx[tx]["responseFields"],
                generation_code_tables,
                tx,
            )
            manager_values = {
                "package": f"{base_package}.manager",
                "base_package": base_package,
                "manager_class": artifact["managerClassName"],
                "request_class": artifact["requestClassName"],
                "response_class": artifact["responseClassName"],
                "transaction_code_java": java_string(tx),
                "response_initializers": (
                    "\n".join(initializers) + "\n" if initializers else ""
                ),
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
                "constructor_block": (
                    f"\n\n    public {artifact['managerClassName']}(TokenService tokenService) {{\n"
                    "        this.tokenService = tokenService;\n"
                    "    }"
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
        response_status = _interact_error_field(
            field_by_tx[tx]["responseFields"],
            _INTERACT_STATUS_NAMES,
            _INTERACT_STATUS_HINTS,
        )
        response_message = _interact_error_field(
            field_by_tx[tx]["responseFields"],
            _INTERACT_MESSAGE_NAMES,
            _INTERACT_MESSAGE_HINTS,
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
                    "transaction_code_java": java_string(tx),
                    "business_error_assignments": _error_assignments(
                        response_status,
                        response_message,
                        "error.getErrorCode().getCode()",
                        "error.getMessage()",
                    ),
                    "system_error_assignments": _error_assignments(
                        response_status,
                        response_message,
                        "ErrorCode.SYSTEM_ERROR.getCode()",
                        "ErrorCode.SYSTEM_ERROR.getMessage()",
                    ),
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
        crypto_entry = (
            ctx.profile.name == "spring-boot"
            and skeleton.has_any_crypto(ctx.ir)
            and transaction["entryType"] == "HTTP"
        )
        entry_template = (
            ctx.profile.template("entry_crypto")
            if crypto_entry
            else ctx.profile.template("entry")
        )
        ctx.writer.write(
            entry_path,
            ctx.engine.render(
                entry_template,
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
                    # 存在条件必填规则时，入口在转发前执行 DTO 的运行时校验。
                    "request_validation": (
                        "        request.validate();\n"
                        if has_conditional_rules(field_by_tx[tx]["requestFields"])
                        else ""
                    ),
                    "codec_class": (
                        skeleton.xml_codec_class(ctx.ir, ctx.profile.name)
                        if str(communication.get("messageFormat") or "JSON").upper()
                        == "XML"
                        else "JsonMessageCodec"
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
        if not layered:
            update["contextSource"] = str(
                context_path.relative_to(ctx.output_dir)
            )
        manifest_item.update(update)
        if (
            layered
            and ctx.profile.generate_entry_tests
            and transaction["entryType"] == "HTTP"
        ):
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
    skeleton_has_crypto = skeleton.has_any_crypto(ctx.ir)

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

    if skeleton_has_crypto:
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
        if not tx_code or not scheme_id or scheme_id == "NONE":
            continue
        algorithms = policy.get("algorithms") or {}
        cipher = algorithms.get("payloadCipher") or "NONE"
        mode = algorithms.get("mode") or "NONE"
        padding = algorithms.get("padding") or "NONE"
        bootstrap_registrations.append(
            f"        profile.putCryptoScheme({java_string(str(tx_code))}, "
            f"{java_string(str(scheme_id))});"
        )
        bootstrap_registrations.append(
            f"        profile.putCryptoAlgorithm({java_string(str(tx_code))}, "
            f"{java_string(str(cipher))}, {java_string(str(mode))}, "
            f"{java_string(str(padding))});"
        )
        bootstrap_registrations.append(
            f"        profile.putCryptoIvPolicy({java_string(str(tx_code))}, "
            f"{java_string(str(policy.get('ivPolicy') or 'NONE'))});"
        )
    if not bootstrap_registrations:
        bootstrap_registrations.append("        // 当前 IR 未配置加解密策略")
    if skeleton_has_crypto and not _is_minimal_skeleton(ctx):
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

    transaction_code_entries = [
        tx
        for tx in ctx.ir["transactions"]
        if str(tx.get("identifierSource") or "TRANSACTION_CODE") == "TRANSACTION_CODE"
    ]
    tx_lines: list[str] = []
    for tx in sorted(transaction_code_entries, key=lambda item: item["transactionCode"]):
        tx_lines.append(
            f"    public static final String {java_constant(tx['transactionCode'])} = "
            f"{java_string(tx['transactionCode'])};"
        )
    ctx.writer.write(
        java_root / "constant" / "TransactionCodes.java",
        ctx.engine.render(
            ctx.profile.template("constants"),
            {
                "package": f"{base_package}.constant",
                "description": "IR 交易码清单。",
                "class_name": "TransactionCodes",
                "constants": "\n".join(tx_lines),
            },
        ),
    )
    ctx.writer.write(
        java_root / "constant" / "GeneratedTransactions.java",
        ctx.engine.render(
            ctx.profile.template("constants"),
            {
                "package": f"{base_package}.constant",
                "description": "IR 交易清单元数据，包含交易码、交易名称和入口类型。",
                "class_name": "GeneratedTransactions",
                "constants": _constant_lines(ctx.ir["transactions"], "transactionCode"),
            },
        ),
    )
    if ctx.profile.name == "hades":
        ctx.writer.write(
            java_root / "constant" / "ErrCodeEnum.java",
            ctx.engine.render(
                "ErrCodeEnum.java.tpl",
                {"package": f"{base_package}.constant"},
            ),
        )

    if not _is_minimal_skeleton(ctx):
        ctx.writer.write(
            java_root / "esb" / "DownstreamClient.java",
            ctx.engine.render(
                ctx.profile.template("downstream"),
                {"package": f"{base_package}.esb"},
            ),
        )

    code_tables = sorted(
        code_tables_for_generation(ctx.ir), key=lambda item: item["codeSetId"]
    )
    if code_tables:
        enum_path = java_root / "constant" / "GeneratedCodeEnum.java"
        ctx.writer.write(
            enum_path,
            render_code_enum_source(
                code_tables,
                package=f"{base_package}.constant",
                engine=ctx.engine,
            ),
        )
        for table in code_tables:
            ctx.manifest["codeTables"].append(
                {
                    "codeSetId": table["codeSetId"],
                    "className": "GeneratedCodeEnum",
                    "source": str(enum_path.relative_to(ctx.output_dir)),
                    "table": table,
                }
            )
    ctx.manifest["adaptationSeams"] = decisions["adaptationSeams"]


def _write_db_module(ctx: GenerationContext) -> None:
    project = ctx.project
    if _is_minimal_skeleton(ctx):
        # hades 数据库模块由 mybatis-generator 生成，骨架阶段不写占位 Java。
        ctx.manifest["persistencePlans"] = ctx.ir["generationDecisions"][
            "persistencePlans"
        ]
        return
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
adapter.socket.enabled=${ADAPTER_SOCKET_ENABLED:false}
"""

_ENCRYPTION_PROPERTY_LINE = "adapter.encryption-enabled=${ADAPTER_CRYPTO_ENABLED:false}"


def _application_properties_content(ir: dict[str, Any]) -> str:
    """无加密工程不输出任何加密配置项。"""
    lines = _APPLICATION_PROPERTIES_CONTENT.splitlines()
    if skeleton.has_any_crypto(ir):
        lines.insert(2, _ENCRYPTION_PROPERTY_LINE)
    return "\n".join(lines) + "\n"

_LOG4J2_CONTENT = """\
<?xml version="1.0" encoding="UTF-8"?>
<Configuration status="WARN">
    <Properties>
        <Property name="LOG_PATH">${sys:LOG_PATH:-logs}</Property>
        <Property name="LOG_PATTERN">%d{yyyy-MM-dd HH:mm:ss.SSS} [%t] %-5level %logger{36} - %msg%n</Property>
    </Properties>
    <Appenders>
        <Console name="Console" target="SYSTEM_OUT">
            <PatternLayout pattern="${LOG_PATTERN}"/>
        </Console>
        <RollingFile name="RollingFile" fileName="${LOG_PATH}/adapter.log"
                     filePattern="${LOG_PATH}/adapter-%d{yyyy-MM-dd}-%i.log.gz">
            <PatternLayout pattern="${LOG_PATTERN}"/>
            <Policies>
                <TimeBasedTriggeringPolicy/>
                <SizeBasedTriggeringPolicy size="20 MB"/>
            </Policies>
            <DefaultRolloverStrategy max="10"/>
        </RollingFile>
    </Appenders>
    <Loggers>
        <Root level="INFO">
            <AppenderRef ref="Console"/>
            <AppenderRef ref="RollingFile"/>
        </Root>
    </Loggers>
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


_TRANSACTION_CODE_FIELD_HINTS = (
    "txcode",
    "trcode",
    "transcode",
    "transactioncode",
    "tradecode",
    "servicecode",
    "jydm",
    "jkdm",
)


def _primary_envelope(ir: dict[str, Any]) -> dict[str, Any]:
    for envelope in ir.get("messageEnvelopes") or []:
        if isinstance(envelope, dict):
            return envelope
    return {}


def _envelope_transaction_code_field(envelope: dict[str, Any]) -> str:
    """Pick the head field that carries the transaction code (默认 TxCode)."""
    for field in envelope.get("requestHeadFields") or []:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or "")
        if name and name.casefold() in _TRANSACTION_CODE_FIELD_HINTS:
            return name
    return "TxCode"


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

    frame_fields = socket.get("frameFields") if isinstance(socket, dict) else None
    binary_frame = (
        str(socket.get("framing") or "").upper() == "BINARY_FRAME"
        and isinstance(frame_fields, list)
        and bool(frame_fields)
    )
    frame_codec_class = "BinaryFrameCodec" if binary_frame else "SocketFrameCodec"
    frame_trailer_bytes = 0
    frame_prefix_bytes = header_bytes + length_bytes
    payload_length_offset = 0
    payload_length_bytes = 0
    message_length_offset = -1
    message_length_bytes = 0
    frame_segments_java = ""
    frame_layout_comment = ""
    if binary_frame:
        segment_lines: list[str] = []
        layout_parts: list[str] = []
        offset = 0
        payload_seen = False
        for field in frame_fields:
            if not isinstance(field, dict):
                continue
            name = str(field.get("name") or "field")
            role = str(field.get("role") or "OTHER").upper()
            length_bytes = _as_int(field.get("lengthBytes"), 0)
            padding = str(field.get("padding") or "NONE").upper()
            constant = field.get("constant")
            constant_java = (
                "null" if constant is None else java_string(str(constant))
            )
            if role == "PAYLOAD":
                payload_seen = True
                frame_prefix_bytes = offset
                layout_parts.append(f"{name}[变长]")
                segment_lines.append(
                    f"        new Segment({java_string(name)}, 0, \"PAYLOAD\", "
                    f"null, \"NONE\")"
                )
                continue
            if role == "PAYLOAD_LENGTH":
                payload_length_offset = offset
                payload_length_bytes = length_bytes
            elif role == "MESSAGE_LENGTH":
                message_length_offset = offset
                message_length_bytes = length_bytes
            segment_lines.append(
                f"        new Segment({java_string(name)}, {length_bytes}, "
                f"\"{role}\", {constant_java}, \"{padding}\")"
            )
            layout_parts.append(f"{name}({length_bytes})")
            offset += length_bytes
            if payload_seen:
                frame_trailer_bytes += length_bytes
        frame_segments_java = ",\n".join(segment_lines)
        frame_layout_comment = " + ".join(layout_parts)

    base_start_lines = [
        "        RegionProfile profile = new RegionProfile();",
        f"        profile.setRegionId({java_string('default')});",
        f"        profile.setCharset({java_string(charset)});",
        f"        profile.setMessageFormat({java_string(message_format)});",
        '        profile.setDownstreamAddress(System.getProperty("adapter.downstream.address", ""));',
    ]
    if skeleton.has_any_crypto(ctx.ir):
        base_start_lines.append("        GeneratedCryptoBootstrap.initialize(profile);")
    base_start_lines.append(
        "        RegionProfileRegistry registry = new InMemoryRegionProfileRegistry().register(profile);"
    )
    if communications:
        xml_codec = skeleton.xml_codec_class(ctx.ir, ctx.profile.name)
        has_crypto = skeleton.has_any_crypto(ctx.ir)
        start_lines = list(base_start_lines)
        if has_crypto:
            # 与 HTTP 共用同一个 CryptoTransport，Socket 侧不再单独实现加解密。
            start_lines += [
                "        CryptoTransport cryptoTransport = new CryptoTransport(",
                '                new CryptoConfig(new GeneratedCryptoPrimitives("HEX")), profile);',
            ]
        start_lines += [
            "        MessageCodecRegistry codecs = new MessageCodecRegistry()",
            "                .register(new JsonMessageCodec())",
            f"                .register(new {xml_codec}());",
            "        SocketGatewayServer gateway = new SocketConstruct().gateway(",
            f"                {java_string('default')}, registry,",
            "                codecs.resolve(profile.getMessageFormat()),",
            '                System.getProperty("adapter.socket.node-number", "")'
            + (", cryptoTransport);" if has_crypto else ");"),
            "        int port = Integer.parseInt(",
            '                System.getProperty("adapter.socket.port", "9000"));',
            "        new SocketServer(gateway, port).start();",
        ]
        start_block = "\n".join(start_lines)
        base_package = ctx.project["basePackage"]
        socket_config_imports = "\n".join(
            [
                f"import {base_package}.socket.SocketGatewayServer;",
                f"import {base_package}.socket.SocketServer;",
                f"import {base_package}.utils.JsonMessageCodec;",
                f"import {base_package}.utils.MessageCodecRegistry;",
                f"import {base_package}.utils.{xml_codec};",
            ]
        ) + "\n"
        socket_config_imports_spring = "\n".join(
            [
                f"import {base_package}.socket.SocketGatewayServer;",
                f"import {base_package}.utils.JsonMessageCodec;",
                f"import {base_package}.utils.MessageCodec;",
                f"import {base_package}.utils.MessageCodecRegistry;",
                f"import {base_package}.utils.{xml_codec};",
                "import org.springframework.context.ApplicationContext;",
            ]
        ) + "\n"
        if has_crypto:
            socket_config_imports += "\n".join(
                [
                    f"import {base_package}.utils.crypto.CryptoConfig;",
                    f"import {base_package}.utils.crypto.CryptoTransport;",
                    f"import {base_package}.utils.crypto.GeneratedCryptoPrimitives;",
                ]
            ) + "\n"
            socket_config_imports_spring += (
                f"import {base_package}.utils.crypto.CryptoTransport;\n"
            )
        socket_config_beans = """
    @Bean
    public MessageCodec envelopeCodec(RegionProfile profile) {
        MessageCodecRegistry codecs = new MessageCodecRegistry()
                .register(new JsonMessageCodec())
                .register(new %(codec)s());
        return codecs.resolve(profile.getMessageFormat());
    }

    @Bean
    public SocketGatewayServer socketGatewayServer(
            RegionProfile profile,
            RegionProfileRegistry registry,
            MessageCodec envelopeCodec,
            ApplicationContext applicationContext,%(crypto_param)s
            ApolloConfig config) {
        return new SocketConstruct().gateway(
                profile.getRegionId(), registry, envelopeCodec,
                applicationContext, config.getNodeNumber()%(crypto_arg)s);
    }
""" % {
            "codec": xml_codec,
            "crypto_param": "\n            CryptoTransport cryptoTransport," if has_crypto else "",
            "crypto_arg": ", cryptoTransport" if has_crypto else "",
        }
    else:
        start_block = "\n".join(
            base_start_lines + ["        // 当前 IR 未声明 SOCKET 入口。"]
        )
        socket_config_imports = ""
        socket_config_imports_spring = ""
        socket_config_beans = ""

    envelope = _primary_envelope(ctx.ir)
    wrapper = envelope.get("wrapper") if isinstance(envelope, dict) else {}
    if not isinstance(wrapper, dict):
        wrapper = {}
    has_crypto = skeleton.has_any_crypto(ctx.ir)
    base_package = ctx.project["basePackage"]
    return {
        # Socket 与 HTTP 共用 CryptoTransport；未启用加解密时钩子直通，也不生成 import。
        "crypto_transport_imports": (
            f"import {base_package}.utils.crypto.CryptoTransport;\n"
            if has_crypto
            else ""
        ),
        "crypto_transport_field": (
            "    private final CryptoTransport cryptoTransport;" if has_crypto else ""
        ),
        "crypto_transport_ctor_param": (
            ",\n            CryptoTransport cryptoTransport" if has_crypto else ""
        ),
        "crypto_transport_assignment": (
            "        this.cryptoTransport = cryptoTransport;" if has_crypto else ""
        ),
        "crypto_transport_param": (
            ",\n            CryptoTransport cryptoTransport" if has_crypto else ""
        ),
        "crypto_transport_arg": ", cryptoTransport" if has_crypto else "",
        "crypto_transport_decrypt_body": (
            "        return cryptoTransport.decrypt(transactionCode, null, null, body);"
            if has_crypto
            else "        return body;"
        ),
        "crypto_transport_encrypt_body": (
            "        return cryptoTransport.encrypt(transactionCode, body).getMessage();"
            if has_crypto
            else "        return body;"
        ),
        "fixed_length_bytes": str(length_bytes),
        "header_bytes": str(header_bytes),
        "length_bytes": str(length_bytes),
        "frame_prefix_bytes": str(frame_prefix_bytes),
        "frame_codec_class": frame_codec_class,
        "frame_trailer_bytes": str(frame_trailer_bytes),
        "frame_segments_java": frame_segments_java,
        "frame_layout_comment": frame_layout_comment,
        "default_charset": java_string(charset),
        "payload_length_field": java_string(
            str(socket.get("payloadLengthField") or "")
        ),
        "payload_length_offset": str(payload_length_offset),
        "payload_length_bytes": str(payload_length_bytes),
        "message_length_offset": str(message_length_offset),
        "message_length_bytes": str(message_length_bytes),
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
        "envelope_root": str(wrapper.get("rootElement") or "message"),
        "envelope_head": str(wrapper.get("headElement") or "head"),
        "envelope_body": str(wrapper.get("bodyElement") or "body"),
        "envelope_field": str(wrapper.get("fieldElement") or "field"),
        "envelope_list": str(wrapper.get("listElement") or "field-list"),
        "envelope_name_attribute": str(wrapper.get("nameAttribute") or "name"),
        "envelope_transaction_code": _envelope_transaction_code_field(envelope),
    }


#: ApolloConfig 集中声明的 adapter.* 配置：字段名、Java 类型与原 @Value 占位符。
#: 键与默认值必须与改造前散落在各模板/生成片段中的取值完全一致。
_APOLLO_BASE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("regionId", "String", "${adapter.region-id:default}"),
    ("charset", "String", "${adapter.charset:UTF-8}"),
    ("messageFormat", "String", "${adapter.message-format:JSON}"),
    ("downstreamAddress", "String", "${adapter.downstream.address:}"),
)

_APOLLO_CRYPTO_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("encryptionEnabled", "boolean", "${adapter.encryption-enabled:false}"),
    ("ciphertextEncoding", "String", "${adapter.crypto.ciphertext-encoding:HEX}"),
    ("peerPublicKey", "String", "${adapter.crypto.peer-public-key:}"),
    ("selfPrivateKey", "String", "${adapter.crypto.self-private-key:}"),
    ("staticSm4Key", "String", "${adapter.crypto.static-sm4-key:}"),
    ("aesKey", "String", "${adapter.crypto.aes-key:}"),
    ("desEdeKey", "String", "${adapter.crypto.des-ede-key:}"),
    ("cryptoIv", "String", "${adapter.crypto.iv:}"),
)

_APOLLO_SOCKET_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("socketPort", "int", "${adapter.socket.port:9000}"),
    ("socketTimeoutSeconds", "int", "${adapter.socket.timeout-seconds:30}"),
    ("nodeNumber", "String", "${adapter.socket.node-number:}"),
)

_APOLLO_TOKEN_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("tokenTtlSeconds", "long", "${adapter.token.ttl-seconds:3600}"),
)


def _apollo_config_values(ctx: GenerationContext) -> dict[str, str]:
    """渲染 ApolloConfig 的字段与 getter，只覆盖本项目实际用到的配置键。"""
    fields: list[tuple[str, str, str]] = list(_APOLLO_BASE_FIELDS)
    if skeleton.has_any_crypto(ctx.ir):
        fields += _APOLLO_CRYPTO_FIELDS
    if skeleton.has_socket_entry(ctx.ir):
        fields += _APOLLO_SOCKET_FIELDS
    if _has_token_field(ctx):
        fields += _APOLLO_TOKEN_FIELDS
    field_lines: list[str] = []
    getter_lines: list[str] = []
    for name, java_type, placeholder in fields:
        field_lines.append(
            f'    @Value("{placeholder}")\n    private {java_type} {name};'
        )
        prefix = "is" if java_type == "boolean" else "get"
        getter_lines.append(
            f"    public {java_type} {prefix}{upper_first(name)}() {{\n"
            f"        return {name};\n"
            "    }"
        )
    return {
        "apollo_config_fields": "\n\n".join(field_lines),
        "apollo_config_getters": "\n\n".join(getter_lines),
    }


def _crypto_skeleton_values(ctx: GenerationContext) -> dict[str, str]:
    """Crypto values are emitted only when a non-NONE scheme is declared."""
    base_package = ctx.project["basePackage"]
    if not skeleton.has_any_crypto(ctx.ir):
        return {
            "crypto_config_imports_spring": "",
            "crypto_config_beans": "",
            "crypto_bootstrap_import": "",
            "crypto_bootstrap_initialize": "",
            "crypto_profile_setters": "",
            "crypto_profile_fields": "",
            "crypto_profile_methods": "",
        }
    imports = "\n".join(
        [
            f"import {base_package}.utils.crypto.CryptoConfig;",
            f"import {base_package}.utils.crypto.CryptoPrimitives;",
            f"import {base_package}.utils.crypto.CryptoTransport;",
            f"import {base_package}.utils.crypto.GeneratedCryptoPrimitives;",
        ]
    ) + "\n"
    beans = """
    @Bean
    public CryptoPrimitives cryptoPrimitives(ApolloConfig config) {
        return new GeneratedCryptoPrimitives(config.getCiphertextEncoding());
    }

    @Bean
    public CryptoConfig cryptoConfig(CryptoPrimitives primitives) {
        return new CryptoConfig(primitives);
    }

    @Bean
    public CryptoTransport cryptoTransport(CryptoConfig cryptoConfig, RegionProfile profile) {
        return new CryptoTransport(cryptoConfig, profile);
    }
"""
    profile_setters = """        profile.setEncryptionEnabled(config.isEncryptionEnabled());
        profile.setPeerPublicKey(config.getPeerPublicKey());
        profile.setSelfPrivateKey(config.getSelfPrivateKey());
        profile.setStaticSm4Key(config.getStaticSm4Key());
        profile.setAesKey(config.getAesKey());
        profile.setDesEdeKey(config.getDesEdeKey());
        profile.setCryptoIv(config.getCryptoIv());"""
    profile_fields = """    private boolean encryptionEnabled;
    private String peerPublicKey;
    private String selfPrivateKey;
    private String staticSm4Key;
    private String aesKey;
    private String desEdeKey;
    private String cryptoIv;
    private final Map<String, String> cryptoSchemes = new LinkedHashMap<>();
    private final Map<String, String> cryptoAlgorithms = new LinkedHashMap<>();
    private final Map<String, String> cryptoModes = new LinkedHashMap<>();
    private final Map<String, String> cryptoPaddings = new LinkedHashMap<>();
    private final Map<String, String> cryptoIvPolicies = new LinkedHashMap<>();"""
    profile_methods = """    public boolean isEncryptionEnabled() { return encryptionEnabled; }
    public void setEncryptionEnabled(boolean encryptionEnabled) { this.encryptionEnabled = encryptionEnabled; }
    public String getPeerPublicKey() { return peerPublicKey; }
    public void setPeerPublicKey(String peerPublicKey) { this.peerPublicKey = peerPublicKey; }
    public String getSelfPrivateKey() { return selfPrivateKey; }
    public void setSelfPrivateKey(String selfPrivateKey) { this.selfPrivateKey = selfPrivateKey; }
    public String getStaticSm4Key() { return staticSm4Key; }
    public void setStaticSm4Key(String staticSm4Key) { this.staticSm4Key = staticSm4Key; }
    public String getAesKey() { return aesKey; }
    public void setAesKey(String aesKey) { this.aesKey = aesKey; }
    public String getDesEdeKey() { return desEdeKey; }
    public void setDesEdeKey(String desEdeKey) { this.desEdeKey = desEdeKey; }
    public String getCryptoIv() { return cryptoIv; }
    public void setCryptoIv(String cryptoIv) { this.cryptoIv = cryptoIv; }

    public void putCryptoScheme(String transactionCode, String scheme) {
        cryptoSchemes.put(transactionCode, scheme);
    }

    public String cryptoScheme(String transactionCode) {
        return cryptoSchemes.get(transactionCode);
    }

    public void putCryptoAlgorithm(
            String transactionCode, String algorithm, String mode, String padding) {
        cryptoAlgorithms.put(transactionCode, algorithm);
        cryptoModes.put(transactionCode, mode);
        cryptoPaddings.put(transactionCode, padding);
    }

    public String cryptoAlgorithm(String transactionCode) {
        return cryptoAlgorithms.get(transactionCode);
    }

    public String cryptoMode(String transactionCode) {
        return cryptoModes.get(transactionCode);
    }

    public String cryptoPadding(String transactionCode) {
        return cryptoPaddings.get(transactionCode);
    }

    public void putCryptoIvPolicy(String transactionCode, String policy) {
        cryptoIvPolicies.put(transactionCode, policy);
    }

    public String cryptoIvPolicy(String transactionCode) {
        return cryptoIvPolicies.get(transactionCode);
    }"""
    return {
        "crypto_config_imports_spring": imports,
        "crypto_config_beans": beans,
        "crypto_bootstrap_import": (
            f"import {base_package}.utils.crypto.GeneratedCryptoBootstrap;"
        ),
        "crypto_bootstrap_initialize": (
            "        GeneratedCryptoBootstrap.initialize(profile);"
        ),
        "crypto_profile_setters": profile_setters,
        "crypto_profile_fields": profile_fields,
        "crypto_profile_methods": profile_methods,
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
    minimal = _is_minimal_skeleton(ctx)
    socket_values = _socket_skeleton_values(ctx)
    crypto_values = _crypto_skeleton_values(ctx)
    apollo_values = _apollo_config_values(ctx)

    for template_name, relative_posix, package_suffix in _SKELETON_IMPL_JAVA_FILES:
        if minimal and relative_posix not in {
            "boot/Application.java",
            skeleton.APOLLO_CONFIG_PATH,
        }:
            continue
        if not skeleton.impl_java_file_enabled(
            relative_posix, ctx.ir, ctx.profile.name
        ):
            continue
        target = impl_java_root / Path(*relative_posix.split("/"))
        values = {
            "base_package": base_package,
            "package": f"{base_package}.{package_suffix}",
        }
        values.update(socket_values)
        values.update(crypto_values)
        values.update(apollo_values)
        ctx.writer.write(target, ctx.engine.render(template_name, values))
        written.append(target.relative_to(ctx.output_dir).as_posix())

    impl_resource_contents = {
        "application.properties": _application_properties_content(ctx.ir),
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

    if not minimal:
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

    for module_key in ("api", "db", "impl"):
        module_dir = ctx.output_dir / modules[module_key]
        for relative_path, content in ctx.profile.extra_module_files(
            module_key=module_key, ir=ctx.ir, project=project
        ).items():
            target = module_dir / Path(*relative_path.split("/"))
            ctx.writer.write(target, content)
            written.append(target.relative_to(ctx.output_dir).as_posix())

    return written


def _write_poms(ctx: GenerationContext) -> list[str]:
    """Write parent + module poms; return scaffold-owned relative paths."""
    project = ctx.project
    modules = project["modules"]
    root_artifact = (
        f"{project['modulePrefix']}{ctx.profile.root_artifact_suffix}"
    )
    owned: list[str] = []
    root_pom = ctx.output_dir / "pom.xml"
    ctx.writer.write(
        root_pom,
        ctx.engine.render(
            ctx.profile.template("root-pom"),
            {
                "group_id": project["basePackage"],
                "artifact_id": root_artifact,
                "project_version": ctx.profile.project_version,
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
                    "parent_artifact": root_artifact,
                    "artifact_id": modules[key],
                    "project_version": ctx.profile.project_version,
                    "properties": ctx.profile.module_properties_xml(key, project),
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

## Test report

`TEST-REPORT.md` is written together with the code: it records module and
code-size statistics, the normal/exception case inventory, and — when generated
with `--run-tests` — the real execution result of
`{modules['impl']}/src/test/java/**/selftest/AdapterSelfTest.java`
(plain JDK, no JUnit dependency).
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
    elif ctx.profile.name == "hades":
        content += f"""
## Run (CZB hades 1.5.9 / JDK 8)

```bash
mvn clean package
java -jar {modules['impl']}/target/{modules['impl']}-1.0.0.jar
```

父 POM 为 `com.czb:hades:1.5.9`，根 artifact 为
`{project['modulePrefix']}-app`。业务接口通过 `InteractApi` 暴露，入口类使用
`@RestController` 表单绑定，服务实现捕获 `BizFailureException` 并通过
`BaseResponse.errCode/errMsg` 返回错误。

Configuration: `{modules['impl']}/src/main/resources/application.properties`
（Apollo / MyBatis / 端口）、`appCtxProvider-dubbo.xml`（Dubbo 注解扫描）、
`log4j2.xml` 与 `mybatis-config.xml`。数据库表与 Mapper 由
`{modules['db']}/src/test/resources/generatorConfig.xml` 配置后运行
`mvn -pl {modules['db']} mybatis-generator:generate` 生成。

Pending integration: hades 父 POM 未提供的行内依赖、Apollo 命名空间/密钥、
Dubbo 注册中心、数据源，以及每个 `TODO(人工业务)` 业务桩。
"""
    ctx.writer.write(ctx.output_dir / "README.md", content)


def _new_manifest(
    ir: dict[str, Any],
    profile: EmitterProfile,
    override_dirs: Sequence[Path],
    profile_source: str,
) -> dict[str, Any]:
    project = ir["generationDecisions"]["project"]
    manifest = {
        "generatorVersion": __version__,
        "templatePackVersion": TEMPLATE_PACK_VERSION,
        "emitterProfile": profile.name,
        "profileSource": profile_source,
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
    return manifest


def _assert_no_template_placeholders(output_dir: Path) -> None:
    """生成后自检：Java 源码里不允许残留未替换的模板占位符。

    只扫描代码区，字符串字面量里的 ``${...}``（Spring 属性占位符）会被跳过。
    """
    offenders: list[str] = []
    for path in sorted(output_dir.rglob("*.java")):
        if "target" in path.relative_to(output_dir).parts:
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        for line_number, token in skeleton.scan_template_placeholders(source):
            offenders.append(
                f"{path.relative_to(output_dir).as_posix()}:{line_number} 残留模板占位符 {token}"
            )
    if offenders:
        raise IRValidationError(
            ["生成物包含未替换的模板占位符:"] + offenders[:20]
        )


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
    skeleton.validate_crypto_policies(ir)
    return ir


def _explicit_profile_request(
    profile: str | EmitterProfile | None,
) -> tuple[str | EmitterProfile | None, str | None]:
    """返回显式画像请求及其来源：CLI/调用方参数优先，其次环境变量。"""
    if profile is not None:
        return profile, "cli"
    env_value = (os.environ.get(PROFILE_ENV_VAR) or "").strip()
    if env_value:
        return env_value, "environment"
    return None, None


def _resolve_profile(
    ir: dict[str, Any], profile: str | EmitterProfile | None
) -> tuple[EmitterProfile, str]:
    """解析实际使用的画像及其来源。

    优先级：CLI/显式参数 > 环境变量 ``ADAPTER_EMITTER_PROFILE`` >
    IR ``generationDecisions.emitterProfile`` > 默认 plain-java。任何一层给出的
    画像名非法都直接抛 ``ValueError``，不做静默回落。
    """
    explicit, source = _explicit_profile_request(profile)
    if explicit is not None:
        try:
            return get_profile(explicit), source or "cli"
        except ValueError as error:
            if source == "environment":
                raise ValueError(
                    f"环境变量 {PROFILE_ENV_VAR} 指定的画像非法: {explicit!r}；"
                    f"可用画像: {', '.join(available_profiles())}"
                ) from error
            raise
    ir_profile = ir.get("generationDecisions", {}).get("emitterProfile")
    if ir_profile:
        return get_profile(ir_profile), "ir"
    return get_profile(DEFAULT_PROFILE_NAME), "default"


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


def _self_test_path(ctx: GenerationContext) -> Path:
    return selftest.self_test_path(
        ctx.output_dir,
        ctx.project["basePackage"],
        ctx.project["modules"]["impl"],
    )


def _self_test_relative(ctx: GenerationContext) -> str:
    return _self_test_path(ctx).relative_to(ctx.output_dir).as_posix()


def _write_self_test(ctx: GenerationContext) -> None:
    """Write the dependency-free self-test class and record its case inventory."""
    if _is_minimal_skeleton(ctx):
        # hades 骨架不包含通用 codec/utils，自检类改由内网流水线执行。
        ctx.manifest["selfTest"] = {
            "generated": False,
            "source": None,
            "normalCases": 0,
            "exceptionCases": 0,
            "cases": [],
        }
        return
    source, cases = selftest.build_self_test(ctx.ir, ctx.profile.name)
    normal = len([case for case in cases if case.get("kind") == "normal"])
    ctx.manifest["selfTest"] = {
        "generated": source is not None,
        "source": _self_test_relative(ctx) if source is not None else None,
        "normalCases": normal,
        "exceptionCases": len(cases) - normal,
        "cases": cases,
    }
    if source is not None:
        ctx.writer.write(_self_test_path(ctx), source)


def _write_test_report(
    ctx: GenerationContext, ir_path: Path, run_tests: bool
) -> None:
    """Write ``TEST-REPORT.md``; optionally execute the self test first."""
    info = ctx.manifest.setdefault(
        "selfTest",
        {"generated": False, "source": None, "normalCases": 0,
         "exceptionCases": 0, "cases": []},
    )
    cases = info.get("cases") or []
    execution: dict[str, Any] | None = None
    if run_tests and cases:
        execution = selftest.run_self_test(
            ctx.output_dir, ctx.ir, ctx.profile.name
        )
    content = test_report.render_test_report(
        ctx.output_dir,
        ctx.ir,
        ctx.profile.name,
        ctx.manifest,
        cases,
        execution,
        generated_at=dt.datetime.fromtimestamp(ir_path.stat().st_mtime),
    )
    ctx.writer.write(ctx.output_dir / test_report.TEST_REPORT_NAME, content)
    info["report"] = test_report.TEST_REPORT_NAME
    info["executed"] = bool(execution and execution.get("executed"))
    if info["executed"]:
        results = execution.get("cases") or []
        info["passed"] = len(
            [item for item in results if item.get("result") == "PASS"]
        )
        info["failed"] = len(
            [item for item in results if item.get("result") == "FAIL"]
        )
    else:
        info["reason"] = (execution or {}).get("reason") or "生成时未请求执行"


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
    emitter, profile_source = _resolve_profile(ir, profile)
    LOGGER.info(
        "画像解析 profile=%s source=%s（scaffold 阶段确定，后续 emit 不可切换）",
        emitter.name,
        profile_source,
    )
    override_dirs = tuple(Path(item) for item in template_dirs)
    engine = TemplateEngine(
        override_dirs=override_dirs,
        profile_subdir=emitter.template_subdir,
        fallback_subdirs=emitter.template_fallback_subdirs,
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
        "profileSource": profile_source,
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
    run_tests: bool = False,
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
    scaffold_profile = scaffold.get("emitterProfile")
    explicit, explicit_source = _explicit_profile_request(profile)
    if explicit is None:
        # 未显式请求画像时沿用 scaffold 阶段定下的结论，来源也沿用其记录。
        emitter = get_profile(scaffold_profile)
        profile_source = str(scaffold.get("profileSource") or "scaffold")
    else:
        emitter, profile_source = _resolve_profile(ir, profile)
        if scaffold_profile and scaffold_profile != emitter.name:
            raise ValueError(
                f"现有脚手架使用画像 {scaffold_profile!r}（来源 "
                f"{scaffold.get('profileSource') or 'scaffold'}），不能切换为 "
                f"{emitter.name!r}（来源 {explicit_source}）：profile 只在 scaffold "
                "阶段确定一次，如需切换请换一个输出目录重新生成"
            )
    LOGGER.info(
        "画像解析 profile=%s source=%s（scaffold 记录=%s）",
        emitter.name,
        profile_source,
        scaffold_profile,
    )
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
        override_dirs=override_dirs,
        profile_subdir=emitter.template_subdir,
        fallback_subdirs=emitter.template_fallback_subdirs,
    )
    manifest = _new_manifest(ir, emitter, override_dirs, profile_source)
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
    _write_self_test(ctx)

    _remove_orphan_files(
        output_dir, previous_emitted, set(writer.emitted_paths), rules
    )

    emitted_java = [
        output_dir / outcome.path
        for outcome in writer.outcomes
        if outcome.status != "ignored" and outcome.path.endswith(".java")
    ]
    _run_post_process(ctx, emitted_java, post_processor, formatter_argv)
    _write_test_report(ctx, ir_path, run_tests)
    _assert_no_template_placeholders(ctx.output_dir)
    return _finalize_manifest(ctx)


def _log_generation_finished(
    manifest: dict[str, Any],
    output_dir: Path,
    phase: str,
    started: float,
) -> None:
    files = manifest.get("files", {})
    LOGGER.info(
        "节点④生成完成 phase=%s outputDir=%s files=%d profile=%s profileSource=%s "
        "transactions=%d codeTables=%d seams=%d durationMs=%.1f",
        phase,
        output_dir,
        len(files) if isinstance(files, dict) else "-",
        manifest.get("emitterProfile", "plain-java"),
        manifest.get("profileSource", "-"),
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
    run_tests: bool = False,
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
        "节点④生成开始 ir=%s outputDir=%s phase=%s clean=%s profileRequested=%s "
        "envProfile=%s templateDirs=%s",
        ir_path,
        output_dir,
        phase,
        clean,
        profile if isinstance(profile, str) else getattr(profile, "name", profile),
        (os.environ.get(PROFILE_ENV_VAR) or "").strip() or "-",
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
            run_tests=run_tests,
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
        run_tests=run_tests,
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
    run_tests: bool = False,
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
        run_tests=run_tests,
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
        help=(
            "发射 profile；优先级：--profile > 环境变量 "
            f"{PROFILE_ENV_VAR} > IR generationDecisions.emitterProfile > plain-java"
        ),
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
    parser.add_argument(
        "--run-tests",
        action="store_true",
        help="生成后编译并运行自检用例，把真实执行结果写入 TEST-REPORT.md",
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
                run_tests=args.run_tests,
            )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"生成失败: {error}", file=sys.stderr)
        return 1
    print(
        f"生成完成: {args.output.resolve()} | "
        f"profile={manifest.get('emitterProfile', 'plain-java')} "
        f"({manifest.get('profileSource', '-')}) | "
        f"交易 {len(manifest.get('transactions', []))} | "
        f"码表 {len(manifest.get('codeTables', []))} | "
        f"seam {len(manifest.get('adaptationSeams', []))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
