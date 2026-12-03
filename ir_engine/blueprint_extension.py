"""Safely extend a copied Java project from a confirmed generation blueprint."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ir_engine.artifact_contract import (
    ARTIFACT_NAME_FIELDS,
    ARTIFACT_ROLE_LAYERS,
    LAYER_CHECK_ROLES,
)
from ir_engine.code_enum import render_code_enum_source
from ir_engine.common import (
    canonical_json,
    code_tables_for_generation,
    java_comment,
    require_java_field_names,
    sha256_file,
    validate_and_load_ir,
    write_text,
)
from ir_engine.managed import end_marker, start_marker
from ir_engine.rendering import (
    accessor_lines,
    field_default_literal,
    field_java_type,
    field_javadoc,
    nested_field_definitions,
)
from ir_engine.validator import check_key_literals
from project_distiller.contract_io import (
    GENERATION_BLUEPRINT_SCHEMA,
    SKELETON_TEMPLATE_SCHEMA,
    load_json,
    validate_contract,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger(__name__)
CHANGE_MANIFEST = "change-manifest.json"
REQUIRED_ROLES = (
    "API_CONTRACT",
    "REQUEST_DTO",
    "RESPONSE_DTO",
    "ENTRY_CONTROLLER",
    "ORCHESTRATION",
    "BUSINESS_MANAGER",
    "BUSINESS_CONTEXT",
)
ROLE_LAYERS = ARTIFACT_ROLE_LAYERS
ROLE_NAME_FIELDS = ARTIFACT_NAME_FIELDS
LAYER_CHECK_LAYERS = LAYER_CHECK_ROLES
HTTP_ENTRY_ANNOTATIONS = {
    "RestController",
    "Controller",
    "RequestMapping",
    "PostMapping",
    "GetMapping",
    "PutMapping",
    "DeleteMapping",
    "PatchMapping",
}
IGNORED_PARTS = {".git", ".idea", ".gradle", "build", "target"}
JAVA_TYPE_RE = re.compile(
    r"^[A-Za-z_$][A-Za-z0-9_$.]*(?:<[A-Za-z0-9_$., ?<>]+>)?$"
)
ANNOTATION_RE = re.compile(r"^@?[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*$")
PACKAGE_RE = re.compile(r"^package\s+([A-Za-z_$][A-Za-z0-9_$.]*)\s*;", re.MULTILINE)
INSTANCE_FIELD_RE = re.compile(
    r"^\s*private\s+(?!static\b)([A-Za-z0-9_$<>, ?\[\].]+)\s+"
    r"([A-Za-z_$][A-Za-z0-9_$]*)\s*;",
    re.MULTILINE,
)


class BlueprintExtensionError(ValueError):
    """The extension cannot be applied without violating its contracts."""


@dataclass(frozen=True)
class ExtensionPlan:
    project_dir: Path
    ir_path: Path
    blueprint_path: Path
    template_path: Path
    ir: dict[str, Any]
    blueprint: dict[str, Any]
    template: dict[str, Any]
    artifacts: dict[tuple[str, str], dict[str, Any]]


def extend_project_copy(
    project_dir: str | Path,
    complete_ir_path: str | Path,
    blueprint_path: str | Path,
) -> dict[str, Any]:
    """Add seven blueprint artifacts per transaction to a copied project.

    All files are rendered and conflict-checked before the first write. The
    source archive is deliberately outside this API.
    """

    plan = _load_plan(project_dir, complete_ir_path, blueprint_path)
    if (plan.project_dir / CHANGE_MANIFEST).exists():
        raise BlueprintExtensionError(f"工程副本已存在 {CHANGE_MANIFEST}，拒绝重复扩展。")

    baseline = _inventory(plan.project_dir)
    additions: dict[Path, tuple[str, list[str]]] = {}
    artifact_targets: set[Path] = set()
    unified = plan.blueprint.get("entryMode") == "UNIFIED_GATEWAY"
    for transaction in plan.ir["transactions"]:
        tx = transaction["transactionCode"]
        artifacts = {
            role: plan.artifacts[(tx, role)]
            for role in REQUIRED_ROLES
            if (tx, role) in plan.artifacts
        }
        field_table = _field_table(plan.ir, tx)
        rendered, nested_additions = _render_transaction(
            plan, tx, artifacts, field_table
        )
        for role, content in rendered.items():
            artifact = artifacts[role]
            target = _artifact_path(plan, artifact)
            additions[target] = (content, [artifact["artifactId"]])
            artifact_targets.add(target)
        additions.update(nested_additions)

    code_enum_relative = _code_enum_relative(plan)
    base_package = str((plan.template.get("basePackage") or {}).get("value") or "")
    skipped_artifacts: list[dict[str, Any]] = []
    code_tables = sorted(
        code_tables_for_generation(plan.ir), key=lambda item: item["codeSetId"]
    )
    if code_enum_relative and code_tables and base_package:
        code_enum_target = plan.project_dir / code_enum_relative
        if code_enum_target.exists():
            skipped_artifacts.append(
                {
                    "path": code_enum_relative,
                    "reason": "目标码表枚举已存在，按扩展约束不修改；新增码表需人工合并。",
                    "codeSetIds": [table["codeSetId"] for table in code_tables],
                }
            )
            LOGGER.warning(
                "扩展模式跳过已有码表枚举 %s；新增码表 %s 需人工合并",
                code_enum_relative,
                ",".join(str(table["codeSetId"]) for table in code_tables),
            )
        else:
            additions[code_enum_target] = (
                render_code_enum_source(
                    code_tables,
                    package=f"{base_package}.constant",
                ),
                [],
            )
            LOGGER.info(
                "扩展模式新增码表枚举 %s，共 %d 个码表",
                code_enum_relative,
                len(code_tables),
            )

    conflicts: list[str] = []
    for path in additions:
        if path.exists():
            conflicts.append(f"新增产物路径已存在: {_relative(plan.project_dir, path)}")
        policy = _protected_policy(plan.template, _relative(plan.project_dir, path))
        if policy in {"IGNORE", "MERGE_ONLY"}:
            conflicts.append(
                f"新增产物触发保护策略 {policy}: {_relative(plan.project_dir, path)}"
            )

    if len(artifact_targets) != len(plan.blueprint["artifacts"]):
        conflicts.append("蓝图产物输出路径发生重复，无法完整写入七类产物。")
    if conflicts:
        raise BlueprintExtensionError("扩展工程预检失败：\n- " + "\n- ".join(conflicts))

    changes: list[dict[str, Any]] = []
    written: list[Path] = []
    try:
        for path, (content, artifact_ids) in sorted(
            additions.items(), key=lambda item: str(item[0])
        ):
            write_text(path, content)
            written.append(path)
            changes.append(
                _change_record(
                    plan.project_dir,
                    path,
                    operation="ADD",
                    baseline_hash=None,
                    artifact_ids=artifact_ids,
                )
            )
    except Exception:
        for path in reversed(written):
            path.unlink(missing_ok=True)
        raise
    result_files = _inventory(plan.project_dir)
    manifest = {
        "manifestVersion": "1.0",
        "blueprintId": plan.blueprint["blueprintId"],
        "blueprintSha256": sha256_file(plan.blueprint_path),
        "confirmedIrSha256": sha256_file(plan.ir_path),
        "templateSha256": sha256_file(plan.template_path),
        "baselineProjectSha256": _inventory_hash(baseline),
        "resultProjectSha256": _inventory_hash(result_files),
        "baselineFiles": baseline,
        "resultFiles": result_files,
        "changes": changes,
        "skippedArtifacts": skipped_artifacts,
        "protectedPaths": [
            {
                "pathPattern": item["pathPattern"],
                "policy": item["policy"],
            }
            for item in plan.template["protectedPaths"]
        ],
    }
    write_text(
        plan.project_dir / CHANGE_MANIFEST,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return manifest


def validate_blueprint_extension(
    project_dir: str | Path,
    complete_ir_path: str | Path,
    blueprint_path: str | Path,
    *,
    compile_project: bool = True,
) -> dict[str, Any]:
    """Verify blueprint structure, authorized changes, protection, and compilation."""

    checks: list[dict[str, Any]] = []
    try:
        plan = _load_plan(project_dir, complete_ir_path, blueprint_path)
    except Exception as error:  # noqa: BLE001 - return one structured validation report
        return _validation_report(
            [_check("blueprint_contract", False, [str(error)], {})]
        )
    checks.append(_check("blueprint_contract", True, [], {}))

    manifest_path = plan.project_dir / CHANGE_MANIFEST
    integrity_issues: list[str] = []
    manifest: dict[str, Any] = {}
    if not manifest_path.is_file():
        integrity_issues.append(f"缺少 {CHANGE_MANIFEST}。")
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            integrity_issues.append(f"{CHANGE_MANIFEST} 不是合法 JSON: {error}")
    if manifest:
        expected_refs = {
            "blueprintId": plan.blueprint["blueprintId"],
            "blueprintSha256": sha256_file(plan.blueprint_path),
            "confirmedIrSha256": sha256_file(plan.ir_path),
            "templateSha256": sha256_file(plan.template_path),
        }
        for key, expected in expected_refs.items():
            if manifest.get(key) != expected:
                integrity_issues.append(f"变更清单 {key} 与输入契约不一致。")
        integrity_issues.extend(_verify_change_integrity(plan, manifest))
    checks.append(
        _check(
            "change_integrity",
            not integrity_issues,
            integrity_issues,
            {"changeCount": len(manifest.get("changes", [])) if manifest else 0},
        )
    )
    skipped_artifacts = [
        item
        for item in (manifest.get("skippedArtifacts") or [])
        if isinstance(item, dict)
    ]
    if skipped_artifacts:
        checks.append(
            _check(
                "existing_code_enum_untouched",
                True,
                [
                    f"{item.get('path')}: {item.get('reason')}"
                    for item in skipped_artifacts
                ],
                {"skippedArtifacts": skipped_artifacts},
                status="warning",
            )
        )

    artifact_issues = _verify_artifacts(plan)
    checks.append(
        _check(
            "blueprint_artifacts",
            not artifact_issues,
            artifact_issues,
            {"artifactCount": len(plan.blueprint["artifacts"])},
        )
    )
    checks.append(_check_runtime_wiring(plan))
    checks.append(check_key_literals(plan.project_dir))

    compile_details: dict[str, Any] = {"skipped": not compile_project}
    compile_issues: list[str] = []
    if compile_project:
        compile_details = _compile_project(plan.project_dir)
        if compile_details["exitCode"] != 0:
            compile_issues.append("工程编译或测试失败。")
    checks.append(
        _check("compile", not compile_issues, compile_issues, compile_details)
    )
    return _validation_report(checks)


def _load_plan(
    project_dir: str | Path,
    complete_ir_path: str | Path,
    blueprint_path: str | Path,
) -> ExtensionPlan:
    project = Path(project_dir).expanduser().resolve()
    ir_path = Path(complete_ir_path).expanduser().resolve()
    blueprint_path = Path(blueprint_path).expanduser().resolve()
    if not project.is_dir() or not (project / "pom.xml").is_file():
        raise BlueprintExtensionError("工程副本不存在或缺少根 pom.xml。")
    if not blueprint_path.is_file():
        raise BlueprintExtensionError(f"生成蓝图不存在: {blueprint_path}")
    ir = validate_and_load_ir(ir_path)
    require_java_field_names(ir)
    blueprint = load_json(blueprint_path)
    validate_contract(blueprint, GENERATION_BLUEPRINT_SCHEMA)
    if blueprint["readiness"]["status"] != "READY" or blueprint["readiness"][
        "unresolvedCount"
    ]:
        raise BlueprintExtensionError("生成蓝图尚未 READY，拒绝写入工程副本。")
    if blueprint["confirmedIrRef"]["confirmationStatus"] != "CONFIRMED":
        raise BlueprintExtensionError("IR 尚未确认。")
    if blueprint["templateRef"]["confirmationStatus"] != "CONFIRMED":
        raise BlueprintExtensionError("骨架模板尚未确认。")

    referenced_ir = _resolve_reference(
        blueprint["confirmedIrRef"]["path"], blueprint_path, expected=ir_path
    )
    if sha256_file(referenced_ir) != sha256_file(ir_path):
        raise BlueprintExtensionError("蓝图引用的 IR 与本次完整 IR 内容不一致。")
    if sha256_file(ir_path) != blueprint["confirmedIrRef"]["sha256"]:
        raise BlueprintExtensionError("完整 IR 的 SHA-256 与蓝图引用不一致。")
    if ir["irVersion"] != blueprint["confirmedIrRef"]["irVersion"]:
        raise BlueprintExtensionError("完整 IR 版本与蓝图引用不一致。")

    template_path = _resolve_reference(blueprint["templateRef"]["path"], blueprint_path)
    if sha256_file(template_path) != blueprint["templateRef"]["sha256"]:
        raise BlueprintExtensionError("骨架模板的 SHA-256 与蓝图引用不一致。")
    template = load_json(template_path)
    validate_contract(template, SKELETON_TEMPLATE_SCHEMA)
    if template["templateVersion"] != blueprint["templateRef"]["templateVersion"]:
        raise BlueprintExtensionError("骨架模板版本与蓝图引用不一致。")
    if template["source"]["archiveSha256"] != blueprint["templateRef"][
        "sourceArchiveSha256"
    ]:
        raise BlueprintExtensionError("骨架模板来源归档摘要与蓝图引用不一致。")
    if template["readiness"]["status"] != "READY" or template["unresolved"]:
        raise BlueprintExtensionError("骨架模板本身尚未 READY。")

    selections = blueprint["placementSelections"]
    selection_by_role = {item["artifactRole"]: item for item in selections}
    if set(selection_by_role) != set(REQUIRED_ROLES) or len(selections) != len(
        REQUIRED_ROLES
    ):
        raise BlueprintExtensionError("位置选择必须恰好覆盖七类蓝图产物。")
    for selection in selections:
        _require_confirmed(selection, f"位置选择 {selection['artifactRole']}")

    layer_checks = blueprint.get("layerPlacementChecks")
    if layer_checks is not None:
        checks_by_id = {item["checkId"]: item for item in layer_checks}
        if set(checks_by_id) != set(LAYER_CHECK_LAYERS) or len(layer_checks) != len(
            LAYER_CHECK_LAYERS
        ):
            raise BlueprintExtensionError("七层位置核对必须恰好覆盖 entry 到 db 七层。")
        module_keys_by_path = {
            item["path"]: item["key"] for item in template["modules"]
        }
        template_layers = {item["layer"]: item for item in template["layers"]}
        base_package = template["basePackage"]["value"]
        for check_id, expected_layer in LAYER_CHECK_LAYERS.items():
            check = checks_by_id[check_id]
            _require_confirmed(check, f"七层位置核对 {check_id}")
            if check["layer"] != expected_layer:
                raise BlueprintExtensionError(
                    f"{check_id} 的架构层必须是 {expected_layer}。"
                )
            module_key = module_keys_by_path.get(check["module"])
            layer_contract = template_layers[expected_layer]
            if module_key is None or module_key not in layer_contract["moduleKeys"]:
                raise BlueprintExtensionError(
                    f"{check_id} 的模块未在已确认的 {expected_layer} 层中声明。"
                )
            if not (
                check["package"] == base_package
                or check["package"].startswith(base_package + ".")
            ):
                raise BlueprintExtensionError(
                    f"{check_id} 的包名不属于基础包 {base_package}。"
                )
            if check["package"] != layer_contract["preferredGenerationPackage"]:
                raise BlueprintExtensionError(
                    f"{check_id} 的包名与已确认模板中的 {expected_layer} 层位置不一致。"
                )

    transactions = {item["transactionCode"]: item for item in ir["transactions"]}
    if any(item["entryType"] != "HTTP" for item in transactions.values()):
        raise BlueprintExtensionError("当前扩展器只支持生成 Controller 的 HTTP 交易。")
    names_by_tx = {
        item["transactionCode"]: item
        for item in ir["generationDecisions"]["artifactNames"]
    }
    artifacts: dict[tuple[str, str], dict[str, Any]] = {}
    issues: list[str] = []
    for item in blueprint["artifacts"]:
        tx = item.get("transactionCode")
        role = item["artifactRole"]
        if tx not in transactions or role not in REQUIRED_ROLES:
            issues.append(f"未知产物范围: {item['artifactId']}")
            continue
        key = (tx, role)
        if key in artifacts:
            issues.append(f"产物重复: {tx}/{role}")
            continue
        artifacts[key] = item
        _require_confirmed(item, f"产物 {item['artifactId']}")
        selection = selection_by_role[role]
        if (item["layer"], item["module"], item["package"]) != (
            ROLE_LAYERS[role],
            selection["module"],
            selection["package"],
        ):
            issues.append(f"产物 {item['artifactId']} 与位置选择不一致。")
        expected_names = dict(names_by_tx[tx])
        expected_names["apiClassName"] = expected_names["classBaseName"] + "Api"
        expected_names["controllerClassName"] = expected_names["classBaseName"] + "Controller"
        expected_names["sharedApiClassName"] = "GatewayApi"
        expected_names["sharedControllerClassName"] = "GatewayController"
        expected_names["_unified_gateway"] = blueprint.get("entryMode") == "UNIFIED_GATEWAY"
        if expected_names["_unified_gateway"] and role in {"API_CONTRACT", "ENTRY_CONTROLLER"}:
            expected_class = (
                "GatewayApi" if role == "API_CONTRACT" else "GatewayController"
            )
        else:
            expected_class = expected_names[ROLE_NAME_FIELDS[role]]
        if item["class"] != expected_class:
            issues.append(f"产物 {item['artifactId']} 类名与 IR 决策不一致。")
        if item["suffix"] and not item["class"].endswith(item["suffix"]):
            issues.append(f"产物 {item['artifactId']} 类名未使用声明后缀。")
        expected_path = (
            Path(item["module"])
            / "src/main/java"
            / Path(*item["package"].split("."))
            / f"{item['class']}.java"
        ).as_posix()
        if item["outputPath"] != expected_path:
            issues.append(f"产物 {item['artifactId']} 输出路径与模块/包/类不一致。")
        if item["conflictPolicy"] != "FAIL":
            issues.append(f"产物 {item['artifactId']} 仅支持 FAIL 冲突策略。")
        for type_name in [item["extends"], *item["implements"]]:
            if type_name is not None and not JAVA_TYPE_RE.fullmatch(type_name):
                issues.append(f"产物 {item['artifactId']} 包含不安全的 Java 类型声明。")
        for annotation in item["annotations"]:
            if not ANNOTATION_RE.fullmatch(annotation):
                issues.append(f"产物 {item['artifactId']} 包含不安全的注解声明。")
        target = (project / item["outputPath"]).resolve()
        try:
            target.relative_to(project)
        except ValueError:
            issues.append(f"产物 {item['artifactId']} 输出路径越出工程副本。")
        if not (project / item["module"] / "pom.xml").is_file():
            issues.append(f"产物 {item['artifactId']} 指向不存在的 Maven 模块。")

    expected_keys = {
        (tx, role) for tx in transactions for role in REQUIRED_ROLES
    }
    unified_gateway = blueprint.get("entryMode") == "UNIFIED_GATEWAY"
    if unified_gateway and transactions:
        shared_roles = {"API_CONTRACT", "ENTRY_CONTROLLER"}
        expected_keys = {
            (tx, role)
            for tx in transactions
            for role in REQUIRED_ROLES
            if role not in shared_roles
        }
        first_tx = next(iter(transactions))
        expected_keys |= {(first_tx, role) for role in shared_roles}
    if set(artifacts) != expected_keys:
        missing = sorted(expected_keys - set(artifacts))
        extra = sorted(set(artifacts) - expected_keys)
        issues.append(f"七类产物覆盖不完整: missing={missing}, extra={extra}")
    if not unified_gateway:
        for tx in transactions:
            api = artifacts.get((tx, "API_CONTRACT"))
            interact = artifacts.get((tx, "ORCHESTRATION"))
            if api and interact and interact["implements"] != [_qualified(api)]:
                issues.append(f"交易 {tx} 的编排类必须只实现本交易独立 API 契约。")
    output_paths = [item["outputPath"] for item in blueprint["artifacts"]]
    if len(output_paths) != len(set(output_paths)):
        issues.append("蓝图包含重复输出路径。")
    if issues:
        raise BlueprintExtensionError("蓝图语义校验失败：\n- " + "\n- ".join(issues))
    return ExtensionPlan(
        project,
        ir_path,
        blueprint_path,
        template_path,
        ir,
        blueprint,
        template,
        artifacts,
    )


def _require_confirmed(item: dict[str, Any], label: str) -> None:
    if item["confidenceStatus"] in {"NEEDS_CONFIRMATION", "UNSUPPORTED"}:
        raise BlueprintExtensionError(f"{label} 的置信状态不可执行。")
    if item["humanConfirmation"]["status"] not in {"CONFIRMED", "NOT_REQUIRED"}:
        raise BlueprintExtensionError(f"{label} 尚未确认。")


def _render_transaction(
    plan: ExtensionPlan,
    tx: str,
    artifacts: dict[str, dict[str, Any]],
    field_table: dict[str, Any],
) -> dict[str, str]:
    names = next(
        item
        for item in plan.ir["generationDecisions"]["artifactNames"]
        if item["transactionCode"] == tx
    )
    unified = plan.blueprint.get("entryMode") == "UNIFIED_GATEWAY"
    request_source, request_nested = _render_dto(
        plan,
        artifacts["REQUEST_DTO"],
        field_table["requestFields"],
    )
    response_source, response_nested = _render_dto(
        plan,
        artifacts["RESPONSE_DTO"],
        field_table["responseFields"],
    )
    rendered: dict[str, str] = {
        "REQUEST_DTO": request_source,
        "RESPONSE_DTO": response_source,
        "BUSINESS_CONTEXT": _render_context(
            artifacts["BUSINESS_CONTEXT"], artifacts["REQUEST_DTO"]
        ),
        "BUSINESS_MANAGER": _render_manager(artifacts, names),
        "ORCHESTRATION": _render_interact(artifacts, names, unified=unified),
    }
    if unified:
        # 统一网关：共享契约/入口聚合所有交易，仅首个交易渲染一次
        if "API_CONTRACT" in artifacts:
            rendered["API_CONTRACT"] = _render_unified_api(plan, artifacts["API_CONTRACT"])
        if "ENTRY_CONTROLLER" in artifacts:
            rendered["ENTRY_CONTROLLER"] = _render_unified_controller(
                plan, artifacts["ENTRY_CONTROLLER"]
            )
    else:
        rendered["API_CONTRACT"] = _render_api_contract(
            artifacts["API_CONTRACT"],
            artifacts["REQUEST_DTO"],
            artifacts["RESPONSE_DTO"],
            names["apiMethodName"],
        )
        rendered["ENTRY_CONTROLLER"] = _render_controller(artifacts, names)
    nested_additions: dict[Path, tuple[str, list[str]]] = {}
    request_path = _artifact_path(plan, artifacts["REQUEST_DTO"])
    for name, source in request_nested.items():
        nested_additions[request_path.parent / f"{name}.java"] = (
            source,
            [artifacts["REQUEST_DTO"]["artifactId"]],
        )
    response_path = _artifact_path(plan, artifacts["RESPONSE_DTO"])
    for name, source in response_nested.items():
        nested_additions[response_path.parent / f"{name}.java"] = (
            source,
            [artifacts["RESPONSE_DTO"]["artifactId"]],
        )
    return rendered, nested_additions


def _gateway_tx_members(plan: ExtensionPlan) -> list[dict[str, Any]]:
    """聚合所有交易的请求/响应/编排类与方法名，供统一网关渲染。"""
    names_by_tx = {
        item["transactionCode"]: item
        for item in plan.ir["generationDecisions"]["artifactNames"]
    }
    members: list[dict[str, Any]] = []
    for transaction in plan.ir["transactions"]:
        tx = transaction["transactionCode"]
        names = names_by_tx[tx]
        members.append(
            {
                "tx": tx,
                "method": names["apiMethodName"],
                "request": _qualified(plan.artifacts[(tx, "REQUEST_DTO")]),
                "request_class": plan.artifacts[(tx, "REQUEST_DTO")]["class"],
                "response": _qualified(plan.artifacts[(tx, "RESPONSE_DTO")]),
                "response_class": plan.artifacts[(tx, "RESPONSE_DTO")]["class"],
                "interact": _qualified(plan.artifacts[(tx, "ORCHESTRATION")]),
                "interact_class": plan.artifacts[(tx, "ORCHESTRATION")]["class"],
                "endpoint": _endpoint_path(plan.ir, tx),
            }
        )
    return members


def _endpoint_path(ir: dict[str, Any], tx: str) -> str:
    for binding in ir.get("communications", []):
        if not isinstance(binding, dict):
            continue
        if tx in binding.get("transactionCodes", []):
            http = binding.get("http") or {}
            path = str(http.get("endpointPath", "")).strip()
            if path:
                if not path.startswith("/"):
                    path = "/" + path
                # 统一网关下每交易一个端点,模板占位符替换为实际交易码,避免 Spring 路径冲突
                if "{transactionCode}" in path:
                    path = path.replace("{transactionCode}", tx)
                return path
    return "/"


def _render_unified_api(plan: ExtensionPlan, artifact: dict[str, Any]) -> str:
    members = _gateway_tx_members(plan)
    imports = sorted({m["request"] for m in members} | {m["response"] for m in members})
    method_lines = [
        f"    {m['response_class']} {m['method']}({m['request_class']} request);"
        for m in members
    ]
    body = "\n".join(method_lines)
    import_lines = "\n".join(
        f"import {value};"
        for value in imports
        if value and not value.startswith(artifact["package"] + ".")
    )
    blocks = [f"package {artifact['package']};", ""]
    if import_lines:
        blocks.extend([import_lines, ""])
    blocks.extend(
        [
            "/** 统一网关 API 契约；聚合全部已确认交易的方法签名。 */",
            f"public interface {artifact['class']} {{",
            body,
            "}",
        ]
    )
    return "\n".join(blocks)


def _render_unified_controller(plan: ExtensionPlan, artifact: dict[str, Any]) -> str:
    members = _gateway_tx_members(plan)
    imports = {
        "org.springframework.web.bind.annotation.PostMapping",
        "org.springframework.web.bind.annotation.RequestBody",
        "org.springframework.web.bind.annotation.RestController",
    }
    for m in members:
        imports.update({m["request"], m["response"], m["interact"]})
    ctor_params = ", ".join(f"{m['interact_class']} {m['method']}Interact" for m in members)
    ctor_assigns = "\n".join(
        f"        this.{m['method']}Interact = {m['method']}Interact;" for m in members
    )
    fields = "\n".join(
        f"    private final {m['interact_class']} {m['method']}Interact;" for m in members
    )
    methods = "\n\n".join(
        f"    @Override\n"
        f'    @PostMapping("{m["endpoint"]}")\n'
        f"    public {m['response_class']} {m['method']}(@RequestBody {m['request_class']} request) {{\n"
        f"        return {m['method']}Interact.{m['method']}(request);\n"
        f"    }}"
        for m in members
    )
    api_type = artifact["implements"][0] if artifact["implements"] else ""
    api_class = api_type.rsplit(".", 1)[-1] if api_type else ""
    if api_type:
        imports.add(api_type)
    body = (
        f"{fields}\n\n"
        f"    public {artifact['class']}({ctor_params}) {{\n"
        f"{ctor_assigns}\n"
        f"    }}\n\n"
        f"{methods}"
    )
    import_lines = "\n".join(
        f"import {value};"
        for value in sorted(imports)
        if value and not value.startswith(artifact["package"] + ".")
    )
    declaration = f"public class {artifact['class']}"
    if api_class:
        declaration += f" implements {api_class}"
    blocks = [f"package {artifact['package']};", ""]
    if import_lines:
        blocks.extend([import_lines, ""])
    blocks.extend(
        [
            "/** 统一网关入口；每交易一个服务端点，按路径分发到对应编排实现。 */",
            "@RestController",
            declaration + " {",
            body,
            "}",
        ]
    )
    return "\n".join(blocks)


def _render_dto(
    plan: ExtensionPlan,
    artifact: dict[str, Any],
    fields: list[dict[str, Any]],
) -> tuple[str, dict[str, str]]:
    inherited = _inherited_fields(plan.project_dir, artifact["extends"])
    own_fields = [field for field in fields if field["name"] not in inherited]
    nested_types = _direct_nested_types(fields, artifact["class"])
    imports: set[str] = set()
    declarations: list[str] = []
    methods: list[str] = []
    for field in own_fields:
        java_type, type_imports = field_java_type(
            field, nested_types=nested_types, owner_class=artifact["class"]
        )
        imports.update(type_imports)
        name = field["name"]
        default_literal = field_default_literal(field)
        initializer = f" = {default_literal}" if default_literal else ""
        declarations.extend(
            [field_javadoc(field), f"    private {java_type} {name}{initializer};", ""]
        )
        methods.extend(accessor_lines(java_type, name))
    nested_sources: dict[str, str] = {}
    for field in own_fields:
        key = f"{artifact['class']}.{field['name']}"
        if key not in nested_types or not field.get("subFields"):
            continue
        inner_name = nested_types[key]
        inner_source, deeper = _render_inner_dto(
            artifact["package"], inner_name, field["subFields"]
        )
        nested_sources[inner_name] = inner_source
        nested_sources.update(deeper)
    serial = "    private static final long serialVersionUID = 1L;"
    rendered_body = "\n\n".join(
        part
        for part in (serial, "\n".join(declarations + methods).rstrip())
        if part
    )
    return (
        _java_source(
            artifact,
            imports,
            rendered_body,
            "由完整 IR 字段表生成；参考工程公共字段通过基类继承。",
        ),
        nested_sources,
    )


def _direct_nested_types(fields: list[dict[str, Any]], owner_class: str) -> dict[str, str]:
    """直接子字段中 OBJECT/ARRAY[OBJECT] → "Owner.field" -> 内部类名映射。"""
    return {
        key: inner_name
        for key, inner_name, _sub_fields in nested_field_definitions(
            fields, owner_class
        )
    }


def _nested_definitions(
    fields: list[dict[str, Any]], owner_class: str
) -> list[tuple[str, list[dict[str, Any]]]]:
    return [
        (inner_name, sub_fields)
        for _key, inner_name, sub_fields in nested_field_definitions(
            fields, owner_class, recursive=True
        )
    ]


def _nested_blueprint_paths(plan: ExtensionPlan) -> set[str]:
    paths: set[str] = set()
    for (tx, role), artifact in plan.artifacts.items():
        if role not in {"REQUEST_DTO", "RESPONSE_DTO"}:
            continue
        fields = _field_table(plan.ir, tx)[
            "requestFields" if role == "REQUEST_DTO" else "responseFields"
        ]
        base = _artifact_path(plan, artifact).parent
        for name, _sub_fields in _nested_definitions(fields, artifact["class"]):
            paths.add(_relative(plan.project_dir, base / f"{name}.java"))
    return paths


def _expected_dto_field_pairs(
    fields: list[dict[str, Any]],
    owner_class: str,
    skip_names: set[str] | None = None,
    recursive: bool = False,
) -> list[tuple[str, str]]:
    """与生成器同规则展开 DTO 字段（默认只展开当前层）。"""
    nested_types = _direct_nested_types(fields, owner_class)
    pairs: list[tuple[str, str]] = []
    skip = skip_names or set()
    for field in fields:
        if field["name"] in skip:
            continue
        pairs.append(
            (
                field_java_type(
                    field, nested_types=nested_types, owner_class=owner_class
                )[0],
                field["name"],
            )
        )
        sub_fields = field.get("subFields") or []
        inner = nested_types.get(f"{owner_class}.{field['name']}")
        if recursive and sub_fields and inner:
            pairs.extend(
                _expected_dto_field_pairs(sub_fields, inner, recursive=True)
            )
    return pairs


def _render_inner_dto(
    package: str,
    class_name: str,
    fields: list[dict[str, Any]],
    depth: int = 1,
) -> tuple[str, dict[str, str]]:
    """Render one nested DTO as a separate top-level class."""
    if depth > 6:
        return "", {}
    nested_types = _direct_nested_types(fields, class_name)
    imports: set[str] = set()
    declarations: list[str] = []
    methods: list[str] = []
    for field in fields:
        java_type, type_imports = field_java_type(
            field, nested_types=nested_types, owner_class=class_name
        )
        imports.update(type_imports)
        name = field["name"]
        default_literal = field_default_literal(field)
        initializer = f" = {default_literal}" if default_literal else ""
        declarations.extend(
            [field_javadoc(field), f"    private {java_type} {name}{initializer};", ""]
        )
        methods.extend(accessor_lines(java_type, name))
    nested_sources: dict[str, str] = {}
    for field in fields:
        key = f"{class_name}.{field['name']}"
        if key not in nested_types or not field.get("subFields"):
            continue
        inner_name = nested_types[key]
        inner_source, deeper = _render_inner_dto(
            package, inner_name, field["subFields"], depth + 1
        )
        nested_sources[inner_name] = inner_source
        nested_sources.update(deeper)
    body = "\n".join(declarations + methods).rstrip()
    import_lines = "\n".join(
        f"import {value};"
        for value in sorted(imports)
        if value and not value.startswith(package + ".")
    )
    blocks = [f"package {package};", ""]
    if import_lines:
        blocks.extend([import_lines, ""])
    blocks.extend(
        [
            "/** 嵌套 DTO — 由字段 subFields 自动生成。 */",
            f"public class {class_name} {{",
            body,
            "}",
        ]
    )
    return "\n".join(blocks), nested_sources


def _render_api_contract(
    artifact: dict[str, Any],
    request: dict[str, Any],
    response: dict[str, Any],
    method_name: str,
) -> str:
    imports = "\n".join(
        f"import {value};" for value in sorted({_qualified(request), _qualified(response)})
    )
    return (
        f"package {artifact['package']};\n\n"
        f"{imports}\n\n"
        "/** 单笔交易 API 契约；避免修改参考工程已有的共享接口。 */\n"
        f"public interface {artifact['class']} {{\n"
        f"    {response['class']} {method_name}({request['class']} request);\n"
        "}\n"
    )


def _render_context(
    context: dict[str, Any], request: dict[str, Any]
) -> str:
    request_type = _qualified(request)
    body = f"""    private final {request['class']} request;
    private final String businessSerialNo;

    public {context['class']}({request['class']} request, String businessSerialNo) {{
        this.request = request;
        this.businessSerialNo = businessSerialNo;
    }}

    public {request['class']} getRequest() {{
        return request;
    }}

    public String getBusinessSerialNo() {{
        return businessSerialNo;
    }}"""
    return _java_source(context, {request_type}, body, "交易处理上下文。")


def _render_manager(
    artifacts: dict[str, dict[str, Any]], names: dict[str, Any]
) -> str:
    manager = artifacts["BUSINESS_MANAGER"]
    request = artifacts["REQUEST_DTO"]
    response = artifacts["RESPONSE_DTO"]
    context = artifacts["BUSINESS_CONTEXT"]
    serial_type = manager["package"] + ".SerialNoGenerator"
    stub_start = start_marker("business-stub")
    stub_end = end_marker()
    body = f"""    public {manager['class']}(SerialNoGenerator serialNoGenerator) {{
        super(serialNoGenerator);
    }}

    @Override
    protected {context['class']} createContext({request['class']} request, String serialNo) {{
        return new {context['class']}(request, serialNo);
    }}

    @Override
    protected void callDownstream({context['class']} context) {{
        // TODO(人工适配): 按已确认的地区档案调用下游。
    }}

    @Override
    public void bizProcessor({context['class']} context) {{
        {stub_start}
        // TODO(人工业务)
        {stub_end}
    }}

    @Override
    protected {response['class']} assembleResponse({context['class']} context) {{
        {response['class']} response = new {response['class']}();
        response.setRequestSerialNo(context.getRequest().getRequestSerialNo());
        return response;
    }}"""
    return _java_source(
        manager,
        {_qualified(request), _qualified(response), _qualified(context), serial_type},
        body,
        f"交易 {java_comment(names['transactionCode'])} 的业务空桩。",
    )


def _render_interact(
    artifacts: dict[str, dict[str, Any]], names: dict[str, Any], unified: bool = False
) -> str:
    interact = artifacts["ORCHESTRATION"]
    request = artifacts["REQUEST_DTO"]
    response = artifacts["RESPONSE_DTO"]
    manager = artifacts["BUSINESS_MANAGER"]
    # 统一网关模式下 Interact 不实现 API 契约，业务方法不得标注 @Override
    override_api = "" if unified else "    @Override\n"
    body = f"""    private final {manager['class']} manager;

    public {interact['class']}({manager['class']} manager) {{
        this.manager = manager;
    }}

{override_api}    public {response['class']} {names['apiMethodName']}({request['class']} request) {{
        return execute(request);
    }}

    @Override
    protected {response['class']} invokeManager({request['class']} request) {{
        return manager.process(request);
    }}

    @Override
    protected {response['class']} newResponse() {{
        return new {response['class']}();
    }}"""
    return _java_source(
        interact,
        {_qualified(request), _qualified(response), _qualified(manager)},
        body,
        "API 薄壳，仅委托已生成的 manager。",
    )


def _render_controller(
    artifacts: dict[str, dict[str, Any]], names: dict[str, Any]
) -> str:
    controller = artifacts["ENTRY_CONTROLLER"]
    request = artifacts["REQUEST_DTO"]
    response = artifacts["RESPONSE_DTO"]
    interact = artifacts["ORCHESTRATION"]
    body = f"""    private final {interact['class']} interact;

    public {controller['class']}({interact['class']} interact) {{
        this.interact = interact;
    }}

    public {response['class']} {names['apiMethodName']}({request['class']} request) {{
        return interact.{names['apiMethodName']}(request);
    }}"""
    return _java_source(
        controller,
        {_qualified(request), _qualified(response), _qualified(interact)},
        body,
        "HTTP 入口薄壳；通讯和加密边界由现有骨架组装。",
    )


def _java_source(
    artifact: dict[str, Any],
    imports: set[str],
    body: str,
    description: str,
) -> str:
    annotations = "\n".join(
        value if value.startswith("@") else "@" + value
        for value in artifact["annotations"]
    )
    declaration = f"public class {artifact['class']}"
    if artifact["extends"]:
        declaration += f" extends {artifact['extends']}"
    if artifact["implements"]:
        declaration += " implements " + ", ".join(artifact["implements"])
    import_lines = "\n".join(
        f"import {value};"
        for value in sorted(imports)
        if value and not value.startswith(artifact["package"] + ".")
    )
    blocks = [f"package {artifact['package']};", ""]
    if import_lines:
        blocks.extend([import_lines, ""])
    blocks.extend(
        [
            f"/** {description} */",
            *((annotations,) if annotations else ()),
            declaration + " {",
            body,
            "}",
        ]
    )
    return "\n".join(blocks)


def _verify_change_integrity(
    plan: ExtensionPlan, manifest: dict[str, Any]
) -> list[str]:
    issues: list[str] = []
    baseline = manifest.get("baselineFiles")
    result = manifest.get("resultFiles")
    changes = manifest.get("changes")
    if not isinstance(baseline, dict) or not isinstance(result, dict) or not isinstance(changes, list):
        return ["变更清单缺少 baselineFiles/resultFiles/changes 结构。"]
    current = _inventory(plan.project_dir)
    if current != result:
        issues.append("当前工程文件集或文件摘要与变更清单的结果快照不一致。")
    if manifest.get("baselineProjectSha256") != _inventory_hash(baseline):
        issues.append("基线快照摘要无效。")
    if manifest.get("resultProjectSha256") != _inventory_hash(result):
        issues.append("结果快照摘要无效。")
    changed_paths = [item.get("path") for item in changes if isinstance(item, dict)]
    changed_path_set = set(changed_paths)
    expected_added = {item["outputPath"] for item in plan.blueprint["artifacts"]}
    expected_added |= _nested_blueprint_paths(plan)
    code_enum_relative = _code_enum_relative(plan)
    if (
        code_enum_relative
        and code_enum_relative in result
        and code_enum_relative not in baseline
    ):
        expected_added.add(code_enum_relative)
    if changed_path_set != expected_added or len(changed_paths) != len(expected_added):
        missing = sorted(expected_added - changed_path_set)
        extra = sorted(changed_path_set - expected_added, key=str)
        issues.append(f"变更清单必须恰好覆盖蓝图产物: missing={missing}, extra={extra}")
    expected_result_paths = set(baseline) | expected_added
    if set(result) != expected_result_paths:
        missing = sorted(expected_result_paths - set(result))
        extra = sorted(set(result) - expected_result_paths)
        issues.append(f"结果文件集不等于基线加蓝图产物: missing={missing}, extra={extra}")
    for item in changes:
        if not isinstance(item, dict):
            issues.append("变更清单包含非对象记录。")
            continue
        relative = item.get("path")
        if relative not in result or item.get("resultSha256") != result.get(relative):
            issues.append(f"变更记录的结果摘要不匹配: {relative}")
        operation = item.get("operation")
        if operation != "ADD":
            issues.append(f"蓝图扩展只允许新增蓝图产物: {relative} -> {operation}")
        if operation == "ADD" and relative in baseline:
            issues.append(f"新增文件已存在于基线: {relative}")
        if operation == "MODIFY" and item.get("baselineSha256") != baseline.get(relative):
            issues.append(f"修改文件的基线摘要不匹配: {relative}")
        policy = _protected_policy(plan.template, str(relative))
        if operation == "MODIFY" and policy in {"IGNORE", "NO_OVERWRITE"}:
            issues.append(f"修改违反保护策略 {policy}: {relative}")
        if operation == "ADD" and policy in {"IGNORE", "MERGE_ONLY"}:
            issues.append(f"新增违反保护策略 {policy}: {relative}")
    for relative, expected_hash in baseline.items():
        if result.get(relative) != expected_hash or current.get(relative) != expected_hash:
            issues.append(f"未授权的基线文件变更: {relative}")
    return issues


def _verify_artifacts(plan: ExtensionPlan) -> list[str]:
    issues: list[str] = []
    for (tx, role), artifact in sorted(plan.artifacts.items()):
        path = _artifact_path(plan, artifact)
        if not path.is_file():
            issues.append(f"蓝图产物缺失: {artifact['outputPath']}")
            continue
        source = path.read_text(encoding="utf-8")
        package_match = PACKAGE_RE.search(source)
        if package_match is None or package_match.group(1) != artifact["package"]:
            issues.append(f"产物 package 不匹配: {artifact['outputPath']}")
        if role == "API_CONTRACT":
            declaration = re.search(
                rf"\bpublic\s+interface\s+{re.escape(artifact['class'])}\s*\{{",
                source,
            )
            if declaration is None:
                issues.append(f"API 接口声明缺失: {artifact['outputPath']}")
            continue
        declaration = _normalized_declaration(source, artifact["class"])
        if declaration is None:
            issues.append(f"产物类声明缺失: {artifact['outputPath']}")
        else:
            expected_tokens = [f"class {artifact['class']}"]
            if artifact["extends"]:
                expected_tokens.append(f"extends {artifact['extends']}")
            if artifact["implements"]:
                expected_tokens.append("implements " + ", ".join(artifact["implements"]))
            expected = " ".join(expected_tokens)
            if expected not in declaration:
                issues.append(f"产物类型关系不匹配: {artifact['outputPath']}")
        for annotation in artifact["annotations"]:
            rendered = annotation if annotation.startswith("@") else "@" + annotation
            if rendered not in source:
                issues.append(f"产物注解缺失: {artifact['outputPath']} -> {rendered}")
        if role in {"REQUEST_DTO", "RESPONSE_DTO"}:
            fields = _field_table(plan.ir, tx)[
                "requestFields" if role == "REQUEST_DTO" else "responseFields"
            ]
            inherited = _inherited_fields(plan.project_dir, artifact["extends"])
            expected_fields = sorted(
                _expected_dto_field_pairs(fields, artifact["class"], inherited)
            )
            actual_fields = sorted(INSTANCE_FIELD_RE.findall(source))
            if expected_fields != actual_fields:
                issues.append(f"DTO 字段与 IR 不匹配: {artifact['outputPath']}")
            for inner_name, sub_fields in _nested_definitions(
                fields, artifact["class"]
            ):
                nested_path = path.parent / f"{inner_name}.java"
                if not nested_path.is_file():
                    issues.append(f"嵌套 DTO 缺失: {inner_name}")
                    continue
                nested_source = nested_path.read_text(encoding="utf-8")
                if f"public class {inner_name}" not in nested_source:
                    issues.append(f"嵌套 DTO 类声明缺失: {inner_name}")
                    continue
                nested_types = _direct_nested_types(sub_fields, inner_name)
                expected_nested = sorted(
                    (
                        field_java_type(
                            sub,
                            nested_types=nested_types,
                            owner_class=inner_name,
                        )[0],
                        sub["name"],
                    )
                    for sub in sub_fields
                )
                actual_nested = sorted(INSTANCE_FIELD_RE.findall(nested_source))
                if expected_nested != actual_nested:
                    issues.append(f"嵌套 DTO 字段与 IR 不匹配: {inner_name}")
    return issues


def _check_runtime_wiring(plan: ExtensionPlan) -> dict[str, Any]:
    issues: list[str] = []
    checked: set[str] = set()
    for (_tx, role), artifact in sorted(plan.artifacts.items()):
        if role != "ENTRY_CONTROLLER" or artifact["class"] in checked:
            continue
        checked.add(artifact["class"])
        path = _artifact_path(plan, artifact)
        if not path.is_file():
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        if _declares_http_entry(source):
            continue
        if _referenced_elsewhere(plan.project_dir, artifact["class"], path):
            continue
        issues.append(
            f"入口类 {artifact['class']} 未声明 HTTP 路由注解，"
            "也未被工程装配代码引用；生成后需人工注册到装配入口，"
            "或改用 Spring 组件扫描式工程。"
        )
    return _check(
        "runtime_wiring",
        not issues,
        issues,
        {"checkedEntryCount": len(checked)},
        status="warning" if issues else "passed",
    )


def _declares_http_entry(source: str) -> bool:
    declaration = re.search(r"\bpublic\s+(?:final\s+)?class\s+[A-Za-z_$]", source)
    if declaration is None:
        return False
    head = source[: declaration.start()]
    return any(
        re.search(rf"@{re.escape(name)}\b", head)
        or re.search(rf"@[A-Za-z0-9_$.]*\.{re.escape(name)}\b", head)
        for name in HTTP_ENTRY_ANNOTATIONS
    )


def _referenced_elsewhere(project_dir: Path, class_name: str, own_path: Path) -> bool:
    pattern = re.compile(rf"\b{re.escape(class_name)}\b")
    resolved_own = own_path.resolve()
    for path in sorted(project_dir.rglob("*.java")):
        if path.resolve() == resolved_own:
            continue
        if _ignored(path.relative_to(project_dir)):
            continue
        if pattern.search(path.read_text(encoding="utf-8", errors="replace")):
            return True
    return False


def _compile_project(project_dir: Path) -> dict[str, Any]:
    mvn = shutil.which("mvn")
    if mvn:
        command = [mvn, "-q", "test"]
        completed = subprocess.run(
            command,
            cwd=project_dir,
            text=True,
            capture_output=True,
            check=False,
            timeout=180,
        )
        return {
            "tool": "mvn",
            "command": command,
            "exitCode": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "diagnostics": [
                line
                for line in (completed.stdout + completed.stderr).splitlines()
                if line.strip()
            ],
        }
    javac = shutil.which("javac")
    if not javac:
        return {
            "tool": "javac",
            "command": [],
            "exitCode": 127,
            "stdout": "",
            "stderr": "未找到 mvn 或 javac。",
            "diagnostics": ["未找到 mvn 或 javac。"],
        }
    sources = sorted(
        path
        for path in project_dir.rglob("*.java")
        if "src/main/java" in path.as_posix() and not _ignored(path.relative_to(project_dir))
    )
    with tempfile.TemporaryDirectory(prefix="blueprint-javac-") as output:
        command = [
            javac,
            "--release",
            "8",
            "-encoding",
            "UTF-8",
            "-Xlint:all",

            "-d",
            output,
            *[str(path) for path in sources],
        ]
        completed = subprocess.run(
            command,
            cwd=project_dir,
            text=True,
            capture_output=True,
            check=False,
            timeout=180,
        )
    return {
        "tool": "javac",
        "command": command[:-len(sources)] + [f"<{len(sources)} Java sources>"],
        "exitCode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "diagnostics": [
            line
            for line in (completed.stdout + completed.stderr).splitlines()
            if line.strip()
        ],
    }


def _resolve_reference(
    raw: str,
    blueprint_path: Path,
    expected: Path | None = None,
) -> Path:
    relative = Path(raw)
    candidates = [PROJECT_ROOT / relative, blueprint_path.parent / relative]
    expected_path = expected.resolve() if expected is not None else None
    expected_hash = (
        sha256_file(expected_path)
        if expected_path is not None and expected_path.is_file()
        else None
    )
    found_declared_path = False
    for candidate in candidates:
        resolved = candidate.resolve()
        if not resolved.is_file():
            continue
        found_declared_path = True
        if expected_hash is None or sha256_file(resolved) == expected_hash:
            return resolved
    if found_declared_path and expected_path is not None:
        raise BlueprintExtensionError(
            f"蓝图引用文件与本次输入内容不一致: {raw}"
        )
    raise BlueprintExtensionError(f"蓝图引用文件不存在或与本次输入不一致: {raw}")


def _code_enum_relative(plan: ExtensionPlan) -> str | None:
    base_package = (plan.template.get("basePackage") or {}).get("value")
    impl_module = next(
        (
            item.get("module")
            for item in plan.blueprint.get("placementSelections") or []
            if item.get("artifactRole") == "ENTRY_CONTROLLER"
        ),
        None,
    )
    if not base_package or not impl_module:
        return None
    return (
        Path(str(impl_module))
        / "src/main/java"
        / Path(*str(base_package).split("."))
        / "constant"
        / "GeneratedCodeEnum.java"
    ).as_posix()


def _artifact_path(plan: ExtensionPlan, artifact: dict[str, Any]) -> Path:
    return (plan.project_dir / artifact["outputPath"]).resolve()


def _field_table(ir: dict[str, Any], tx: str) -> dict[str, Any]:
    return next(item for item in ir["fieldTables"] if item["transactionCode"] == tx)


def _qualified(artifact: dict[str, Any]) -> str:
    return f"{artifact['package']}.{artifact['class']}"


def _find_type_source(project_dir: Path, qualified_name: str) -> Path:
    relative = Path(*qualified_name.split(".")).with_suffix(".java")
    matches = [
        path
        for path in project_dir.glob(f"*/src/main/java/{relative.as_posix()}")
        if path.is_file()
    ]
    if len(matches) != 1:
        raise BlueprintExtensionError(
            f"类型 {qualified_name} 的源文件数量应为 1，实际为 {len(matches)}。"
        )
    return matches[0].resolve()


def _inherited_fields(project_dir: Path, extends_type: str | None) -> set[str]:
    if not extends_type:
        return set()
    source_path = _find_type_source(project_dir, extends_type.split("<", 1)[0])
    return {name for _type, name in INSTANCE_FIELD_RE.findall(source_path.read_text(encoding="utf-8"))}


def _normalized_declaration(source: str, class_name: str) -> str | None:
    match = re.search(
        rf"\b(?:public\s+)?class\s+{re.escape(class_name)}\b([^{{]*)\{{",
        source,
        re.DOTALL,
    )
    if match is None:
        return None
    return " ".join((f"class {class_name}" + match.group(1)).split())


def _protected_policy(template: dict[str, Any], relative: str) -> str | None:
    matched: list[str] = []
    for item in template["protectedPaths"]:
        pattern = item["pathPattern"]
        if fnmatch.fnmatch(relative, pattern) or (
            pattern.startswith("**/") and fnmatch.fnmatch(relative, pattern[3:])
        ):
            matched.append(item["policy"])
    priority = ["IGNORE", "NO_OVERWRITE", "AST_MERGE_REQUIRED", "MERGE_ONLY"]
    return next((item for item in priority if item in matched), None)


def _inventory(project_dir: Path) -> dict[str, str]:
    return {
        _relative(project_dir, path): sha256_file(path)
        for path in sorted(project_dir.rglob("*"))
        if path.is_file()
        and path.name != CHANGE_MANIFEST
        and not _ignored(path.relative_to(project_dir))
    }


def _ignored(relative: Path) -> bool:
    return any(part in IGNORED_PARTS for part in relative.parts)


def _inventory_hash(files: dict[str, str]) -> str:
    return hashlib.sha256(canonical_json(files).encode("utf-8")).hexdigest()


def _relative(project_dir: Path, path: Path) -> str:
    return path.resolve().relative_to(project_dir.resolve()).as_posix()


def _change_record(
    project_dir: Path,
    path: Path,
    *,
    operation: str,
    baseline_hash: str | None,
    artifact_ids: list[str],
) -> dict[str, Any]:
    return {
        "path": _relative(project_dir, path),
        "operation": operation,
        "artifactIds": sorted(artifact_ids),
        "baselineSha256": baseline_hash,
        "resultSha256": sha256_file(path),
    }


def _check(
    check_id: str,
    passed: bool,
    issues: list[str],
    details: dict[str, Any],
    *,
    status: str | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "passed": passed,
        "status": status or ("passed" if passed else "failed"),
        "issues": [{"message": issue} for issue in issues],
        "details": details,
    }


def _validation_report(checks: list[dict[str, Any]]) -> dict[str, Any]:
    failed = [item for item in checks if item.get("status") == "failed"]
    warnings = [item for item in checks if item.get("status") == "warning"]
    skipped = [item for item in checks if item.get("status") == "skipped"]
    passed_count = len(checks) - len(failed) - len(warnings) - len(skipped)
    return {
        "reportVersion": "1.0",
        "passed": not failed,
        "summary": {
            "total": len(checks),
            "passed": passed_count,
            "failed": len(failed),
            "warnings": len(warnings),
            "skipped": len(skipped),
            "warningIssueCount": sum(len(item["issues"]) for item in warnings),
            "issueCount": sum(len(item["issues"]) for item in checks),
        },
        "checks": checks,
    }
