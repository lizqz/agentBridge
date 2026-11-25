"""Resolve confirmed IR and a skeleton template into a data-only file plan."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .contract_io import (
    GENERATION_BLUEPRINT_SCHEMA,
    SKELETON_TEMPLATE_SCHEMA,
    load_json,
    sha256_file,
    validate_contract,
    write_contract,
)
from .errors import ContractValidationError
from .models import LAYERS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
IR_SCHEMA = PROJECT_ROOT / "ir" / "interface-adapter-ir.schema.json"

ARTIFACT_SPECS = (
    ("API_CONTRACT", "entry", "apiClassName"),
    ("REQUEST_DTO", "entry", "requestClassName"),
    ("RESPONSE_DTO", "entry", "responseClassName"),
    ("ENTRY_CONTROLLER", "entry", "controllerClassName"),
    ("ORCHESTRATION", "orchestration", "interactClassName"),
    ("BUSINESS_MANAGER", "business", "managerClassName"),
    ("BUSINESS_CONTEXT", "business", "contextClassName"),
)
UNSAFE_CLASS_ANNOTATIONS = {
    "RequestMapping",
    "PostMapping",
    "GetMapping",
    "PutMapping",
    "DeleteMapping",
    "PatchMapping",
    "ComponentScan",
    "Bean",
    "ConfigurationProperties",
    "Import",
    "PropertySource",
}
LAYER_CHECK_SPECS = tuple(
    (f"LAYER_ANCHOR_{layer.upper()}", layer) for layer in LAYERS
)
LAYER_PACKAGE_SUFFIXES = {
    "entry": "controller",
    "orchestration": "impl",
    "business": "manager",
    "adaptation": "utils",
    "downstream": "esb",
    "config": "config",
    "db": "db",
}


def build_generation_blueprint(
    *,
    confirmed_ir_path: str | Path,
    skeleton_template_path: str | Path,
    placement_selections: list[dict[str, str]],
    layer_placement_checks: list[dict[str, str]] | None = None,
    template_confirmation_status: str = "PENDING",
) -> dict[str, Any]:
    """Build an exact artifact plan without invoking or changing the generator."""

    ir_path = Path(confirmed_ir_path).resolve()
    template_path = Path(skeleton_template_path).resolve()
    ir = load_json(ir_path)
    template = load_json(template_path)
    validate_contract(ir, IR_SCHEMA)
    validate_contract(template, SKELETON_TEMPLATE_SCHEMA)

    if template_confirmation_status not in {"PENDING", "CONFIRMED"}:
        raise ContractValidationError("模板确认状态只能是 PENDING 或 CONFIRMED。")
    selections = _normalize_selections(placement_selections)
    layer_checks = (
        _normalize_layer_checks(layer_placement_checks)
        if layer_placement_checks is not None
        else []
    )
    placement_by_role = {item["artifactRole"]: item for item in selections}
    artifacts = _resolve_artifacts(ir, template, placement_by_role)
    pending_selection_paths = [
        f"$.placementSelections[{index}]"
        for index, item in enumerate(selections)
        if item["humanConfirmation"]["status"] != "CONFIRMED"
    ]
    pending_paths = list(pending_selection_paths)
    pending_layer_paths = [
        f"$.layerPlacementChecks[{index}]"
        for index, item in enumerate(layer_checks)
        if item["humanConfirmation"]["status"] != "CONFIRMED"
    ]
    pending_paths.extend(pending_layer_paths)
    if template_confirmation_status != "CONFIRMED":
        pending_paths.insert(0, "$.templateRef")
    template_readiness = template["readiness"]["status"]
    template_unresolved = template["unresolved"]
    if template_readiness != "READY":
        pending_paths.append("$.templateRef.readiness")
    pending_paths.extend(
        f"$.templateRef.unresolved[{index}]"
        for index, _item in enumerate(template_unresolved)
    )
    reasons = []
    if template_confirmation_status != "CONFIRMED":
        reasons.append("骨架模板尚未人工确认。")
    if template_readiness != "READY":
        reasons.append(f"骨架模板尚未就绪：{template_readiness}。")
    if template_unresolved:
        reasons.append(f"骨架模板仍有 {len(template_unresolved)} 项未解决决策。")
    if pending_selection_paths:
        reasons.append("一个或多个生成位置选择尚未人工确认。")
    if pending_layer_paths:
        reasons.append("一个或多个七层位置核对项尚未人工确认。")

    if template_readiness == "UNSUPPORTED":
        readiness_status = "BLOCKED"
    elif pending_paths:
        readiness_status = "NEEDS_CONFIRMATION"
    else:
        readiness_status = "READY"

    blueprint_id = f"blueprint-{sha256_file(ir_path)[:8]}-{sha256_file(template_path)[:8]}"
    blueprint = {
        "blueprintVersion": "1.0",
        "blueprintId": blueprint_id,
        "generatedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "confirmedIrRef": {
            "path": _workspace_reference(ir_path),
            "sha256": sha256_file(ir_path),
            "irVersion": ir["irVersion"],
            "confirmationStatus": "CONFIRMED",
        },
        "templateRef": {
            "path": _workspace_reference(template_path),
            "sha256": sha256_file(template_path),
            "templateVersion": template["templateVersion"],
            "sourceArchiveSha256": template["source"]["archiveSha256"],
            "confirmationStatus": template_confirmation_status,
        },
        "placementSelections": selections,
        "artifacts": artifacts,
        "entryMode": "UNIFIED_GATEWAY" if _is_unified_gateway(ir) else "PER_TRANSACTION",
        "readiness": {
            "status": readiness_status,
            "reasons": reasons,
            "unresolvedCount": len(set(pending_paths)),
        },
    }
    if layer_placement_checks is not None:
        blueprint["layerPlacementChecks"] = layer_checks
    return blueprint


def write_generation_blueprint(
    *,
    confirmed_ir_path: str | Path,
    skeleton_template_path: str | Path,
    placement_selections: list[dict[str, str]],
    layer_placement_checks: list[dict[str, str]] | None = None,
    output_path: str | Path,
    template_confirmation_status: str = "PENDING",
) -> Path:
    blueprint = build_generation_blueprint(
        confirmed_ir_path=confirmed_ir_path,
        skeleton_template_path=skeleton_template_path,
        placement_selections=placement_selections,
        layer_placement_checks=layer_placement_checks,
        template_confirmation_status=template_confirmation_status,
    )
    return write_contract(
        blueprint,
        schema_path=GENERATION_BLUEPRINT_SCHEMA,
        output_path=output_path,
    )


def suggest_placement_selections(
    skeleton_template: dict[str, Any] | str | Path,
) -> list[dict[str, str]]:
    """Derive editable placement candidates from real template exemplars."""

    template = (
        load_json(skeleton_template)
        if isinstance(skeleton_template, (str, Path))
        else skeleton_template
    )
    validate_contract(template, SKELETON_TEMPLATE_SCHEMA)
    modules = {item["key"]: item["path"] for item in template["modules"]}
    layers = {item["layer"]: item for item in template["layers"]}
    naming = {
        item["artifactRole"]: item for item in template["namingConventions"]
    }
    contracts: dict[str, list[dict[str, Any]]] = {}
    for item in template["typeContracts"]:
        contracts.setdefault(item["artifactRole"], []).append(item)

    result: list[dict[str, str]] = []
    base_package = template["basePackage"]["value"]
    for role, layer, _name_field in ARTIFACT_SPECS:
        package_name = ""
        module_key = ""
        contract = (contracts.get(role) or [None])[0]
        if contract:
            package_name = contract["sourceType"].rsplit(".", 1)[0]
            module_key = contract["moduleKey"]
        elif naming.get(role, {}).get("examples"):
            package_name = naming[role]["examples"][0].rsplit(".", 1)[0]

        layer_contract = layers[layer]
        roots = list(layer_contract.get("packageRoots") or [])
        if package_name and not module_key:
            matching_roots = [
                root
                for root in roots
                if package_name == root["package"]
                or package_name.startswith(root["package"] + ".")
            ]
            if matching_roots:
                module_key = matching_roots[0]["moduleKey"]
        if not package_name:
            package_name = layer_contract.get("preferredGenerationPackage")
            if not package_name and roots:
                package_name = roots[0]["package"]
            if not package_name:
                package_name = f"{base_package}.{LAYER_PACKAGE_SUFFIXES[layer]}"
        if not module_key:
            matching_roots = [
                root for root in roots if package_name == root["package"]
            ]
            module_key = (
                matching_roots[0]["moduleKey"]
                if matching_roots
                else next(
                    (
                        key
                        for key in layer_contract.get("moduleKeys", [])
                        if key in modules
                    ),
                    next(iter(modules), ""),
                )
            )
        if not module_key or module_key not in modules:
            raise ContractValidationError(
                f"{role} 无法为 {layer} 层推导默认模块。"
            )
        result.append(
            {
                "artifactRole": role,
                "layer": layer,
                "module": modules[module_key],
                "package": package_name,
                "confirmationStatus": "PENDING",
            }
        )
    return result


def suggest_layer_placement_checks(
    skeleton_template: dict[str, Any] | str | Path,
) -> list[dict[str, str]]:
    """Return one editable, non-generating placement check for every layer."""

    template = (
        load_json(skeleton_template)
        if isinstance(skeleton_template, (str, Path))
        else skeleton_template
    )
    validate_contract(template, SKELETON_TEMPLATE_SCHEMA)
    module_paths = {item["key"]: item["path"] for item in template["modules"]}
    layers = {item["layer"]: item for item in template["layers"]}
    base_package = template["basePackage"]["value"]
    result: list[dict[str, str]] = []
    for check_id, layer in LAYER_CHECK_SPECS:
        layer_contract = layers[layer]
        package_name = layer_contract.get("preferredGenerationPackage")
        roots = list(layer_contract.get("packageRoots") or [])
        if not package_name and roots:
            package_name = roots[0]["package"]
        if not package_name:
            package_name = f"{base_package}.{LAYER_PACKAGE_SUFFIXES[layer]}"

        matching_root = next(
            (
                item
                for item in roots
                if package_name == item["package"]
                or package_name.startswith(item["package"] + ".")
            ),
            None,
        )
        module_key = (
            matching_root["moduleKey"]
            if matching_root
            else next(
                (
                    item
                    for item in layer_contract.get("moduleKeys", [])
                    if item in module_paths
                ),
                next(iter(module_paths), ""),
            )
        )
        if not module_key:
            raise ContractValidationError(f"{layer} 层无法推导默认模块。")
        result.append(
            {
                "checkId": check_id,
                "layer": layer,
                "module": module_paths[module_key],
                "package": package_name,
                "confirmationStatus": "PENDING",
            }
        )
    return result


def _normalize_selections(
    placement_selections: list[dict[str, str]],
) -> list[dict[str, Any]]:
    normalized = []
    seen: set[str] = set()
    for selection in placement_selections:
        role = selection.get("artifactRole", "")
        if not role or role in seen:
            raise ContractValidationError(f"生成位置的 artifactRole 缺失或重复：{role!r}")
        seen.add(role)
        status = selection.get("confirmationStatus", "PENDING")
        if status not in {"PENDING", "CONFIRMED"}:
            raise ContractValidationError(f"{role} 的位置确认状态无效：{status}")
        human_confirmation = {
            "status": status,
            "summary": selection.get("confirmationSummary", "待用户确认生成位置。"),
        }
        normalized.append(
            {
                "artifactRole": role,
                "layer": selection["layer"],
                "module": selection["module"],
                "package": selection["package"],
                "evidence": [
                    {
                        "kind": "HUMAN",
                        "fieldPath": f"placementSelections.{role}",
                        "description": "本次任务的生成位置选择。",
                    }
                ],
                "confidenceStatus": (
                    "HUMAN_CONFIRMED" if status == "CONFIRMED" else "NEEDS_CONFIRMATION"
                ),
                "humanConfirmation": human_confirmation,
            }
        )
    return normalized


def _normalize_layer_checks(
    layer_placement_checks: list[dict[str, str]],
) -> list[dict[str, Any]]:
    expected = dict(LAYER_CHECK_SPECS)
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in layer_placement_checks:
        check_id = item.get("checkId", "")
        if check_id not in expected or check_id in seen:
            raise ContractValidationError(
                f"七层位置核对项缺失、重复或未知：{check_id!r}"
            )
        seen.add(check_id)
        layer = item.get("layer", "")
        if layer != expected[check_id]:
            raise ContractValidationError(
                f"{check_id} 的架构层必须是 {expected[check_id]}。"
            )
        status = item.get("confirmationStatus", "PENDING")
        if status not in {"PENDING", "CONFIRMED"}:
            raise ContractValidationError(f"{check_id} 的确认状态无效：{status}")
        normalized.append(
            {
                "checkId": check_id,
                "layer": layer,
                "module": item["module"],
                "package": item["package"],
                "evidence": [
                    {
                        "kind": "HUMAN",
                        "fieldPath": f"layerPlacementChecks.{check_id}",
                        "description": "用户对真实工程七层位置的核对结果。",
                    }
                ],
                "confidenceStatus": (
                    "HUMAN_CONFIRMED"
                    if status == "CONFIRMED"
                    else "NEEDS_CONFIRMATION"
                ),
                "humanConfirmation": {
                    "status": status,
                    "summary": item.get(
                        "confirmationSummary", "待用户核对该层的模块和包位置。"
                    ),
                },
            }
        )
    missing = set(expected) - seen
    if missing:
        raise ContractValidationError(
            "七层位置核对项不完整，缺少：" + "、".join(sorted(missing))
        )
    return normalized


def _is_unified_gateway(ir: dict[str, Any]) -> bool:
    """所有通讯绑定均为统一入口路由（SOCKET 的 TRANSACTION_CODE 或 HTTP 的 DIRECT_MANAGER）时，合并为统一网关。"""
    comms = ir.get("communications", [])
    if not comms:
        return False
    strategies = {
        str(binding.get("routingStrategy", ""))
        for binding in comms
        if isinstance(binding, dict)
    }
    strategies.discard("")
    if not strategies:
        return False
    return strategies.issubset({"TRANSACTION_CODE", "DIRECT_MANAGER"})


def _resolve_artifacts(
    ir: dict[str, Any],
    template: dict[str, Any],
    placement_by_role: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    unified_gateway = _is_unified_gateway(ir)
    artifacts = []
    annotations_by_role = _annotations_by_role(template)
    names_by_transaction = {
        item["transactionCode"]: item for item in ir["generationDecisions"]["artifactNames"]
    }
    shared_roles = {"API_CONTRACT", "ENTRY_CONTROLLER"} if unified_gateway else set()
    first_tx = ir["transactions"][0]["transactionCode"] if ir["transactions"] else None
    for transaction in ir["transactions"]:
        transaction_code = transaction["transactionCode"]
        names = dict(names_by_transaction[transaction_code])
        names["apiClassName"] = names["classBaseName"] + "Api"
        names["controllerClassName"] = names["classBaseName"] + "Controller"
        # 统一网关模式：API 契约与入口控制器为共享产物，仅首个交易生成一次
        names["sharedApiClassName"] = "GatewayApi"
        names["sharedControllerClassName"] = "GatewayController"
        names["_unified_gateway"] = unified_gateway
        for role, layer, name_field in ARTIFACT_SPECS:
            if role in shared_roles and transaction_code != first_tx:
                continue
            placement = placement_by_role.get(role)
            if placement is None:
                raise ContractValidationError(f"未选择 {role} 的生成位置。")
            if role in shared_roles:
                class_name = names["sharedApiClassName"] if role == "API_CONTRACT" else names["sharedControllerClassName"]
            else:
                class_name = names[name_field]
            extends_type, implements_types = _type_relations(
                role,
                names,
                template,
                placement_by_role,
            )
            output_path = (
                Path(placement["module"])
                / "src/main/java"
                / Path(*placement["package"].split("."))
                / f"{class_name}.java"
            ).as_posix()
            artifacts.append(
                {
                    "artifactId": f"{transaction_code}:{role}",
                    "artifactRole": role,
                    "layer": layer,
                    "transactionCode": transaction_code,
                    "module": placement["module"],
                    "package": placement["package"],
                    "class": class_name,
                    "suffix": _class_suffix(class_name, names["classBaseName"]),
                    "extends": extends_type,
                    "implements": implements_types,
                    "annotations": annotations_by_role.get(role, []),
                    "outputPath": output_path,
                    "conflictPolicy": "FAIL",
                    "evidence": [
                        {
                            "kind": "CONFIRMED_IR",
                            "fieldPath": (
                                f"generationDecisions.artifactNames[{transaction_code}].{name_field}"
                            ),
                            "description": "类名来自已确认 IR 的生成决策。",
                        },
                        {
                            "kind": "SKELETON_TEMPLATE",
                            "fieldPath": f"placementSelections.{role}",
                            "description": "模块、包名和类型关系来自已选骨架模板。",
                        },
                    ],
                    "confidenceStatus": placement["confidenceStatus"],
                    "humanConfirmation": dict(placement["humanConfirmation"]),
                }
            )
    return artifacts


def _type_relations(
    role: str,
    names: dict[str, Any],
    template: dict[str, Any],
    placement_by_role: dict[str, dict[str, Any]],
) -> tuple[str | None, list[str]]:
    if role == "REQUEST_DTO":
        return _template_type(template, "BaseRequest"), []
    if role == "RESPONSE_DTO":
        return _template_type(template, "BaseResponse"), []
    if role == "ORCHESTRATION":
        base = _template_type(template, "AbstractInteractTemplate")
        extends_type = (
            f"{base}<{names['requestClassName']}, {names['responseClassName']}>"
            if base
            else None
        )
        api_placement = placement_by_role.get("API_CONTRACT")
        if api_placement is None:
            raise ContractValidationError("未选择 API_CONTRACT 的生成位置。")
        # 统一网关模式：Interact 不实现共享契约，由 GatewayController 委托
        if names.get("_unified_gateway"):
            return extends_type, []
        api_type = f"{api_placement['package']}.{names['apiClassName']}"
        return extends_type, [api_type]
    if role == "ENTRY_CONTROLLER" and names.get("_unified_gateway"):
        api_placement = placement_by_role.get("API_CONTRACT")
        if api_placement is None:
            raise ContractValidationError("未选择 API_CONTRACT 的生成位置。")
        api_type = f"{api_placement['package']}.{names['sharedApiClassName']}"
        return None, [api_type]
    if role == "BUSINESS_MANAGER":
        base = _template_type(template, "AbstractBizManager")
        if base:
            return (
                (
                    f"{base}<{names['requestClassName']}, "
                    f"{names['responseClassName']}, {names['contextClassName']}>"
                ),
                [],
            )
    return None, []


def _template_type(template: dict[str, Any], simple_name: str) -> str | None:
    for contract in template["typeContracts"]:
        if contract["sourceType"].rsplit(".", 1)[-1] == simple_name:
            return str(contract["sourceType"])
    return None


def _annotations_by_role(template: dict[str, Any]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for item in template["commonAnnotations"]:
        role = item["artifactRole"]
        if role == "SHARED_COMPONENT":
            continue
        values = grouped.setdefault(role, [])
        for annotation in item["annotations"]:
            if annotation.rsplit(".", 1)[-1] in UNSAFE_CLASS_ANNOTATIONS:
                continue
            if annotation not in values:
                values.append(annotation)
    return {role: sorted(values) for role, values in grouped.items()}


def _class_suffix(class_name: str, class_base_name: str) -> str:
    if class_name.startswith(class_base_name):
        return class_name[len(class_base_name) :]
    return ""


def _workspace_reference(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.name
