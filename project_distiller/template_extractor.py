"""Extract an executable skeleton-template contract from a Java project."""

from __future__ import annotations

import hashlib
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ground_truth import HumanLayerMapping
from .models import LAYERS, ClassResult, JavaClass

IGNORED_PARTS = {".git", ".idea", ".gradle", ".vscode", "build", "target"}
TYPE_HEADER_RE = re.compile(
    r"\b(?P<abstract>abstract\s+)?(?P<kind>class|interface|enum|record)\s+"
    r"(?P<name>[A-Za-z_$][\w$]*)\s*(?P<tail>[^;{]*)\{",
    re.DOTALL,
)
EXTENDS_RE = re.compile(r"\bextends\s+(.+?)(?=\bimplements\b|$)", re.DOTALL)
IMPLEMENTS_RE = re.compile(r"\bimplements\s+(.+)$", re.DOTALL)

NAMING_RULES = (
    ("ENTRY_CONTROLLER", "entry", "Controller"),
    ("ORCHESTRATION", "orchestration", "InteractImpl"),
    ("BUSINESS_MANAGER", "business", "Manager"),
    ("BUSINESS_CONTEXT", "business", "Context"),
    ("REQUEST_DTO", "entry", "Request"),
    ("RESPONSE_DTO", "entry", "Response"),
    ("API_CONTRACT", "entry", "Api"),
    ("DATABASE_MAPPER", "db", "Mapper"),
    ("DOWNSTREAM_CLIENT", "downstream", "Client"),
    ("CONFIGURATION", "config", "Config"),
    ("REGISTRY", "config", "Registry"),
    ("ADAPTER", "adaptation", "Adapter"),
    ("CODEC", "adaptation", "Codec"),
    ("PROVIDER", "adaptation", "Provider"),
    ("ASSEMBLY", "config", "Construct"),
    ("ROUTER", "entry", "Router"),
)

REUSABLE_SUFFIXES = (
    "Adapter",
    "Client",
    "Codec",
    "Config",
    "Construct",
    "Filter",
    "GatewayServer",
    "Provider",
    "Registry",
    "Router",
    "Util",
)


def extract_skeleton_template(
    *,
    project_root: Path,
    archive_path: Path,
    classes: Iterable[JavaClass],
    class_results: Iterable[ClassResult],
    depends_metadata: dict[str, Any],
    human_mapping: HumanLayerMapping,
    distillation_report_sha256: str,
) -> dict[str, Any]:
    """Build a v1 template using deterministic project facts and reviewed layers."""

    java_classes = list(classes)
    results = list(class_results)
    generated_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    archive_sha256 = _sha256_file(archive_path)
    build, modules = _extract_build(project_root)
    module_names = [item["artifactId"] for item in modules]
    module_keys = {item["artifactId"]: item["key"] for item in modules}
    base_package = _common_package(java_classes)
    module_prefix = _module_prefix(module_names)
    result_by_name = {item.class_name: item for item in results}
    source_by_name = {item.qualified_name: item for item in java_classes}

    layers, layer_unresolved = _extract_layers(
        java_classes,
        result_by_name,
        module_names,
        module_keys,
        human_mapping,
    )
    naming_conventions = _extract_naming_conventions(java_classes)
    type_contracts = _extract_type_contracts(
        project_root,
        java_classes,
        module_names,
        module_keys,
    )
    common_annotations = _extract_common_annotations(java_classes)
    resource_placements = _extract_resources(project_root, module_names, module_keys)
    extension_points = _extract_extension_points(type_contracts)
    reusable_components = _extract_reusable_components(type_contracts)
    protected_paths = _protected_paths(modules)

    unresolved = list(layer_unresolved)
    human_reviewed = all(
        item["humanConfirmation"]["status"] == "CONFIRMED"
        for item in [build, base_package, module_prefix, *modules]
    )
    if not human_reviewed:
        unresolved.append(
            {
                "id": "template-human-review",
                "fieldPath": "$",
                "description": "模板尚未经过网页人工确认，当前只可作为待审阅候选。",
                "candidates": [],
                **_decision_metadata(
                    [_evidence("SAFETY_POLICY", None, "生成前必须人工确认可执行模板。")],
                    confidence="HIGH",
                ),
            }
        )

    readiness = {
        "status": "NEEDS_CONFIRMATION" if unresolved else "READY",
        "reasons": [item["description"] for item in unresolved],
        "requiredConfirmations": [item["fieldPath"] for item in unresolved],
    }
    project_name = project_root.name or archive_path.stem
    template: dict[str, Any] = {
        "templateVersion": "1.0",
        "templateId": f"skeleton-{archive_sha256[:16]}",
        "templateName": project_name,
        "generatedAt": generated_at,
        "source": {
            "projectName": project_name,
            "archiveName": archive_path.name,
            "archiveSha256": archive_sha256,
            "distillationReportSha256": distillation_report_sha256,
            "productionJavaSourceFiles": int(
                depends_metadata.get("production_java_source_files", len(java_classes))
            ),
            "depends": {
                "engine": str(depends_metadata.get("engine", "Depends CLI")),
                "sourceCoverage": float(depends_metadata.get("source_coverage", 0.0)),
                "productionTypeCoverage": float(
                    depends_metadata.get("production_type_coverage", 0.0)
                ),
            },
        },
        "readiness": readiness,
        "build": build,
        "basePackage": base_package,
        "modulePrefix": module_prefix,
        "modules": modules,
        "layers": layers,
        "namingConventions": naming_conventions,
        "typeContracts": type_contracts,
        "commonAnnotations": common_annotations,
        "resourcePlacements": resource_placements,
        "extensionPoints": extension_points,
        "reusableComponents": reusable_components,
        "protectedPaths": protected_paths,
        "unresolved": unresolved,
    }

    # Keep package facts traceable even when a class has no executable layer decision.
    classified_names = {name for name in result_by_name if name in source_by_name}
    if len(classified_names) != len(java_classes):
        template["readiness"] = {
            "status": "UNSUPPORTED",
            "reasons": ["存在未纳入分层结果的生产类，模板不能安全执行。"],
            "requiredConfirmations": ["$.layers"],
        }
    return template


def _extract_build(project_root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    root_pom = project_root / "pom.xml"
    if root_pom.is_file():
        return _extract_maven_build(project_root, root_pom)

    evidence = [_evidence("SOURCE_PATH", None, "未找到 Maven 或 Gradle 根构建描述文件。")]
    build = {
        "system": "OTHER",
        "rootDescriptor": ".",
        "packaging": "unknown",
        **_decision_metadata(evidence, confidence="UNDETERMINED"),
    }
    module = {
        "key": "root",
        "artifactId": project_root.name,
        "path": ".",
        "role": "other",
        "packaging": "unknown",
        "dependencies": [],
        **_decision_metadata(evidence, confidence="UNDETERMINED"),
    }
    return build, [module]


def _extract_maven_build(
    project_root: Path,
    root_pom: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    root = ET.parse(root_pom).getroot()
    namespace = _xml_namespace(root)
    group_id = _xml_text(root, "groupId", namespace) or _xml_text(
        root, "parent/groupId", namespace
    )
    artifact_id = _xml_text(root, "artifactId", namespace)
    version = _xml_text(root, "version", namespace) or _xml_text(
        root, "parent/version", namespace
    )
    java_version = (
        _xml_text(root, "properties/maven.compiler.release", namespace)
        or _xml_text(root, "properties/maven.compiler.source", namespace)
        or _xml_text(root, "properties/java.version", namespace)
    )
    encoding = _xml_text(root, "properties/project.build.sourceEncoding", namespace)
    root_packaging = _xml_text(root, "packaging", namespace) or "jar"
    module_paths = [
        (node.text or "").strip()
        for node in root.findall(_xml_path("modules/module", namespace))
        if (node.text or "").strip()
    ]
    build_evidence = [
        _evidence(
            "POM_XML",
            "pom.xml",
            f"根 POM 声明 {group_id}:{artifact_id}:{version} 和 {len(module_paths)} 个模块。",
        )
    ]
    build = {
        "system": "MAVEN",
        "rootDescriptor": "pom.xml",
        "packaging": root_packaging,
        **_decision_metadata(build_evidence),
    }
    build.update(
        {
            key: value
            for key, value in {
                "groupId": group_id,
                "artifactId": artifact_id,
                "version": version,
                "javaVersion": java_version,
                "sourceEncoding": encoding,
            }.items()
            if value
        }
    )

    modules: list[dict[str, Any]] = []
    for relative_path in module_paths:
        descriptor = project_root / relative_path / "pom.xml"
        if not descriptor.is_file():
            continue
        module_root = ET.parse(descriptor).getroot()
        module_ns = _xml_namespace(module_root)
        module_name = _xml_text(module_root, "artifactId", module_ns) or relative_path
        packaging = _xml_text(module_root, "packaging", module_ns) or "jar"
        dependencies = _maven_dependencies(module_root, module_ns)
        role = _module_role(module_name)
        modules.append(
            {
                "key": _unique_module_key(role, relative_path, modules),
                "artifactId": module_name,
                "path": relative_path,
                "role": role,
                "packaging": packaging,
                "dependencies": dependencies,
                **_decision_metadata(
                    [
                        _evidence(
                            "POM_XML",
                            f"{relative_path}/pom.xml",
                            f"子 POM 声明 artifactId={module_name}, packaging={packaging}。",
                        )
                    ]
                ),
            }
        )
    if not modules:
        modules.append(
            {
                "key": "root",
                "artifactId": artifact_id or project_root.name,
                "path": ".",
                "role": "other",
                "packaging": root_packaging,
                "dependencies": [],
                **_decision_metadata(build_evidence),
            }
        )
    return build, modules


def _extract_layers(
    classes: list[JavaClass],
    result_by_name: dict[str, ClassResult],
    module_names: list[str],
    module_keys: dict[str, str],
    human_mapping: HumanLayerMapping,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grouped: dict[str, dict[tuple[str, str], list[JavaClass]]] = {
        layer: defaultdict(list) for layer in LAYERS
    }
    confidence_by_layer: dict[str, list[str]] = {layer: [] for layer in LAYERS}
    for java_class in classes:
        result = result_by_name.get(java_class.qualified_name)
        if result is None:
            continue
        layer, confidence = _effective_layer(result)
        if layer is None:
            continue
        module = _module_for_source(java_class.source_file, module_names)
        grouped[layer][(module_keys.get(module, "root"), java_class.package_name)].append(
            java_class
        )
        confidence_by_layer[layer].append(confidence)

    manual_layers = {rule.normalized_layer for rule in human_mapping.rules}
    layers: dict[str, Any] = {}
    unresolved: list[dict[str, Any]] = []
    for layer in LAYERS:
        roots = []
        for (module_key, package_name), items in sorted(grouped[layer].items()):
            roots.append(
                {
                    "moduleKey": module_key,
                    "package": package_name,
                    "exemplars": sorted(item.qualified_name for item in items)[:8],
                }
            )
        preferred = _preferred_package(layer, roots)
        evidence = [
            _evidence(
                "MANUAL_MAPPING" if layer in manual_layers else "DEPENDS_GRAPH",
                human_mapping.source_name,
                (
                    f"{layer} 层从 {len(roots)} 个真实模块/包组合和逐类交叉核验结果归纳。"
                ),
            )
        ]
        confidence = _lowest_confidence(confidence_by_layer[layer])
        if not roots:
            confidence = "UNDETERMINED"
            unresolved.append(
                {
                    "id": f"layer-{layer}-missing",
                    "fieldPath": f"$.layers.{layer}",
                    "description": f"未找到可归入 {layer} 层的生产类。",
                    "candidates": [],
                    **_decision_metadata(evidence, confidence=confidence),
                }
            )
        elif preferred is None:
            unresolved.append(
                {
                    "id": f"layer-{layer}-preferred-package",
                    "fieldPath": f"$.layers.{layer}.preferredGenerationPackage",
                    "description": f"{layer} 层存在多个实际包，需要人工选择新代码落点。",
                    "candidates": [
                        f"{item['moduleKey']}:{item['package']}" for item in roots
                    ],
                    **_decision_metadata(evidence, confidence=confidence),
                }
            )
        layers[layer] = {
            "layer": layer,
            "moduleKeys": sorted({item["moduleKey"] for item in roots}),
            "packageRoots": roots,
            "preferredGenerationPackage": preferred,
            **_decision_metadata(evidence, confidence=confidence),
        }
    return [layers[layer] for layer in LAYERS], unresolved


def _effective_layer(result: ClassResult) -> tuple[str | None, str]:
    human_layer = result.human_annotation.split("（", 1)[0]
    if human_layer in LAYERS:
        return human_layer, "HIGH"
    if result.layer and result.layer == result.ai_layer:
        return result.layer, "HIGH"
    if result.layer:
        return result.layer, "MEDIUM"
    if result.ai_layer:
        return result.ai_layer, "LOW"
    return None, "UNDETERMINED"


def _preferred_package(layer: str, roots: list[dict[str, Any]]) -> str | None:
    if len(roots) == 1:
        return str(roots[0]["package"])
    preferred_suffixes = {
        "entry": (".controller",),
        "orchestration": (".impl", ".orchestration"),
        "business": (".manager", ".business"),
        "adaptation": (".utils", ".adaptation"),
        "downstream": (".esb", ".downstream"),
        "config": (".config",),
        "db": (".mapper", ".db"),
    }[layer]
    for suffix in preferred_suffixes:
        matches = [item for item in roots if item["package"].endswith(suffix)]
        if len(matches) == 1:
            return str(matches[0]["package"])
    return None


def _extract_naming_conventions(classes: list[JavaClass]) -> list[dict[str, Any]]:
    conventions = []
    for role, layer, suffix in NAMING_RULES:
        examples = sorted(
            item.qualified_name for item in classes if item.simple_name.endswith(suffix)
        )
        if not examples:
            continue
        conventions.append(
            {
                "artifactRole": role,
                "prefix": "",
                "pattern": f"{{ClassBase}}{suffix}",
                "suffix": suffix,
                "examples": examples[:8],
                **_decision_metadata(
                    [
                        _evidence(
                            "TYPE_DECLARATION",
                            None,
                            f"{len(examples)} 个生产类型使用 {suffix} 后缀。",
                        )
                    ]
                ),
            }
        )
    return conventions


def _extract_type_contracts(
    project_root: Path,
    classes: list[JavaClass],
    module_names: list[str],
    module_keys: dict[str, str],
) -> list[dict[str, Any]]:
    contracts = []
    for java_class in classes:
        source_path = project_root / java_class.source_file
        try:
            source = source_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        declaration = _parse_type_declaration(source, java_class.simple_name)
        if declaration is None:
            continue
        if not (
            declaration["abstract"]
            or declaration["kind"] == "INTERFACE"
            or declaration["extendsTypes"]
            or declaration["implementsTypes"]
        ):
            continue
        contracts.append(
            {
                "artifactRole": _type_role(java_class.simple_name),
                "sourceType": java_class.qualified_name,
                "moduleKey": module_keys.get(
                    _module_for_source(java_class.source_file, module_names),
                    "root",
                ),
                "typeKind": declaration["kind"],
                "extends": declaration["extendsTypes"],
                "implements": declaration["implementsTypes"],
                **_decision_metadata(
                    [
                        _evidence(
                            "TYPE_DECLARATION",
                            java_class.source_file,
                            declaration["excerpt"],
                        )
                    ]
                ),
            }
        )
    return sorted(contracts, key=lambda item: item["sourceType"])


def _parse_type_declaration(source: str, expected_name: str) -> dict[str, Any] | None:
    for match in TYPE_HEADER_RE.finditer(source):
        if match.group("name") != expected_name:
            continue
        tail = " ".join(match.group("tail").split())
        extends_match = EXTENDS_RE.search(tail)
        implements_match = IMPLEMENTS_RE.search(tail)
        return {
            "kind": match.group("kind").upper(),
            "abstract": bool(match.group("abstract")),
            "extendsTypes": _split_type_list(extends_match.group(1) if extends_match else ""),
            "implementsTypes": _split_type_list(
                implements_match.group(1) if implements_match else ""
            ),
            "excerpt": " ".join(match.group(0).rsplit("{", 1)[0].split()),
        }
    return None


def _split_type_list(value: str) -> list[str]:
    if not value:
        return []
    result: list[str] = []
    current: list[str] = []
    depth = 0
    for character in value.strip():
        if character == "<":
            depth += 1
        elif character == ">":
            depth = max(0, depth - 1)
        if character == "," and depth == 0:
            result.append("".join(current).strip())
            current = []
        else:
            current.append(character)
    if current:
        result.append("".join(current).strip())
    return [item for item in result if item]


def _extract_common_annotations(classes: list[JavaClass]) -> list[dict[str, Any]]:
    occurrences: Counter[tuple[str, str]] = Counter()
    for java_class in classes:
        role = _type_role(java_class.simple_name)
        for annotation in java_class.annotations:
            occurrences[(role, annotation.split("(", 1)[0])] += 1
    return [
        {
            "artifactRole": role,
            "annotations": [annotation],
            **_decision_metadata(
                [
                    _evidence(
                        "ANNOTATION",
                        None,
                        (
                            f"{count} 个 {role} 类型声明了类型级注解 {annotation}。"
                            if role != "SHARED_COMPONENT"
                            else f"{count} 个生产类型声明了类型级注解 {annotation}。"
                        ),
                    )
                ]
            ),
        }
        for (role, annotation), count in sorted(occurrences.items())
    ]


def _extract_resources(
    project_root: Path,
    module_names: list[str],
    module_keys: dict[str, str],
) -> list[dict[str, Any]]:
    resources = []
    for path in sorted(project_root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(project_root)
        if any(part in IGNORED_PARTS for part in relative.parts):
            continue
        if not {"src", "main", "resources"}.issubset(relative.parts):
            continue
        relative_path = relative.as_posix()
        resources.append(
            {
                "resourceRole": path.stem.upper().replace("-", "_").replace(".", "_"),
                "moduleKey": module_keys.get(
                    _module_for_source(relative_path, module_names),
                    "root",
                ),
                "pathPattern": relative_path,
                "format": path.suffix.lstrip(".").upper() or "FILE",
                **_decision_metadata(
                    [_evidence("RESOURCE_PATH", relative_path, "发现现有主资源文件。")]
                ),
            }
        )
    return resources


def _extract_extension_points(type_contracts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    extension_points = []
    for contract in type_contracts:
        if contract["typeKind"] != "INTERFACE" and not _is_abstract_contract(contract):
            continue
        qualified_name = contract["sourceType"]
        package_name, _, type_name = qualified_name.rpartition(".")
        extension_points.append(
            {
                "name": type_name,
                "layer": _layer_for_role(contract["artifactRole"]),
                "moduleKey": contract["moduleKey"],
                "package": package_name,
                "contractType": (
                    "IMPLEMENT" if contract["typeKind"] == "INTERFACE" else "EXTEND"
                ),
                "contract": qualified_name,
                "description": f"通过 {type_name} 扩展现有骨架行为。",
                **_copy_decision_metadata(contract),
            }
        )
    return extension_points


def _extract_reusable_components(type_contracts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    reusable = []
    for contract in type_contracts:
        simple_name = contract["sourceType"].rsplit(".", 1)[-1]
        if not (
            contract["typeKind"] == "INTERFACE"
            or _is_abstract_contract(contract)
            or simple_name.startswith(("Abstract", "Base", "Transport"))
            or simple_name.endswith(REUSABLE_SUFFIXES)
        ):
            continue
        reusable.append(
            {
                "className": simple_name,
                "moduleKey": contract["moduleKey"],
                "package": contract["sourceType"].rpartition(".")[0],
                "layer": _layer_for_role(contract["artifactRole"]),
                "reuseMode": "REFERENCE_ONLY",
                **_copy_decision_metadata(contract),
            }
        )
    return reusable


def _protected_paths(modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    policies = [
        (".git/**", "IGNORE", "版本库内部文件不进入模板。"),
        (".github/**", "NO_OVERWRITE", "项目级自动化配置不可由生成器覆盖。"),
        (".idea/**", "IGNORE", "IDE 用户文件不进入模板。"),
        (".vscode/**", "IGNORE", "IDE 用户文件不进入模板。"),
        ("**/target/**", "IGNORE", "构建产物不进入模板。"),
        ("**/build/**", "IGNORE", "构建产物不进入模板。"),
        ("**/src/main/java/**/*Manager.java", "AST_MERGE_REQUIRED", "保护人工业务方法体。"),
        ("**/src/main/resources/**", "MERGE_ONLY", "环境配置和资源只能显式合并。"),
    ]
    db_modules = [item["path"] for item in modules if item["role"] == "db"]
    policies.extend(
        (f"{module}/**", "NO_OVERWRITE", "持久化内容只有在 IR 明确确认后才允许新增。")
        for module in db_modules
    )
    return [
        {
            "pathPattern": pattern,
            "policy": policy,
            "reason": reason,
            **_decision_metadata(
                [_evidence("SAFETY_POLICY", None, reason)],
                confidence="HIGH",
            ),
        }
        for pattern, policy, reason in policies
    ]


def _common_package(classes: list[JavaClass]) -> dict[str, Any]:
    split_packages = [item.package_name.split(".") for item in classes if item.package_name]
    common: list[str] = []
    if split_packages:
        for values in zip(*split_packages):
            if len(set(values)) != 1:
                break
            common.append(values[0])
    value = ".".join(common)
    examples = sorted({item.package_name for item in classes})[:8]
    return {
        "value": value,
        **_decision_metadata(
            [
                _evidence(
                    "PACKAGE_DECLARATION",
                    None,
                    f"{len(classes)} 个生产类型的共同包前缀为 {value}; 示例：{examples}。",
                )
            ],
            confidence="HIGH" if value else "UNDETERMINED",
        ),
    }


def _module_prefix(module_names: list[str]) -> dict[str, Any]:
    value = os.path.commonprefix(module_names).rstrip("-_.") if module_names else ""
    return {
        "value": value,
        **_decision_metadata(
            [
                _evidence(
                    "POM_XML",
                    "pom.xml",
                    f"模块名 {module_names} 的共同前缀为 {value!r}。",
                )
            ],
            confidence="HIGH" if value else "UNDETERMINED",
        ),
    }


def _module_for_source(source_file: str, module_names: list[str]) -> str:
    first = Path(source_file).parts[0] if Path(source_file).parts else "."
    if first in module_names:
        return first
    for module in module_names:
        if source_file.startswith(module + "/"):
            return module
    return "."


def _module_role(module_name: str) -> str:
    lowered = module_name.lower()
    if "api" in lowered:
        return "api"
    if "db" in lowered or "persistence" in lowered:
        return "db"
    if "impl" in lowered or "service" in lowered:
        return "impl"
    return "other"


def _unique_module_key(
    role: str,
    relative_path: str,
    existing: list[dict[str, Any]],
) -> str:
    used = {item["key"] for item in existing}
    if role not in used:
        return role
    fallback = re.sub(r"[^a-z0-9_-]+", "-", relative_path.lower()).strip("-_")
    candidate = fallback or "module"
    index = 2
    while candidate in used:
        candidate = f"{fallback or 'module'}-{index}"
        index += 1
    return candidate


def _is_abstract_contract(contract: dict[str, Any]) -> bool:
    return contract["artifactRole"].startswith("ABSTRACT_")


def _type_role(simple_name: str) -> str:
    if simple_name.startswith("Abstract"):
        if "Interact" in simple_name:
            return "ABSTRACT_ORCHESTRATION_TEMPLATE"
        if simple_name.endswith("Manager"):
            return "ABSTRACT_BUSINESS_TEMPLATE"
        return "ABSTRACT_TEMPLATE"
    if simple_name.startswith("Base"):
        if simple_name.endswith("Request"):
            return "REQUEST_BASE_TYPE"
        if simple_name.endswith("Response"):
            return "RESPONSE_BASE_TYPE"
        return "BASE_TYPE"
    for role, _layer, suffix in NAMING_RULES:
        if simple_name.endswith(suffix):
            return role
    return "SHARED_COMPONENT"


def _layer_for_role(role: str) -> str:
    for candidate, layer, _suffix in NAMING_RULES:
        if candidate == role:
            return layer
    if role in {"ABSTRACT_ORCHESTRATION_TEMPLATE", "ABSTRACT_TEMPLATE"}:
        return "orchestration"
    if role == "ABSTRACT_BUSINESS_TEMPLATE":
        return "business"
    if role in {"REQUEST_BASE_TYPE", "RESPONSE_BASE_TYPE"}:
        return "entry"
    return "business"


def _lowest_confidence(values: list[str]) -> str:
    order = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "UNDETERMINED": 0}
    if not values:
        return "UNDETERMINED"
    return min(values, key=order.__getitem__)


def _decision_metadata(
    evidence: list[dict[str, Any]],
    *,
    confidence: str = "HIGH",
) -> dict[str, Any]:
    confidence_map = {
        "HIGH": "DETERMINISTIC",
        "MEDIUM": "HIGH_CONFIDENCE",
        "LOW": "NEEDS_CONFIRMATION",
        "UNDETERMINED": "NEEDS_CONFIRMATION",
    }
    return {
        "evidence": evidence,
        "confidenceStatus": confidence_map[confidence],
        "humanConfirmation": {
            "status": "PENDING",
            "summary": "待用户核对该模板决策。",
        },
    }


def _copy_decision_metadata(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "evidence": list(item["evidence"]),
        "confidenceStatus": item["confidenceStatus"],
        "humanConfirmation": dict(item["humanConfirmation"]),
    }


def _evidence(kind: str, source_path: str | None, excerpt: str) -> dict[str, Any]:
    kind_map = {
        "POM_XML": "POM",
        "SOURCE_PATH": "JAVA_SOURCE",
        "PACKAGE_DECLARATION": "JAVA_SOURCE",
        "TYPE_DECLARATION": "JAVA_SOURCE",
        "ANNOTATION": "JAVA_SOURCE",
        "RESOURCE_PATH": "RESOURCE",
        "MANUAL_MAPPING": "HUMAN",
        "DEPENDS_GRAPH": "DEPENDS_STRUCTURE_GRAPH",
        "SAFETY_POLICY": "RULE",
    }
    evidence: dict[str, Any] = {
        "kind": kind_map[kind],
        "description": excerpt,
    }
    if source_path:
        evidence["sourceFile"] = source_path
    evidence["excerpt"] = excerpt
    return evidence


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _xml_namespace(root: ET.Element) -> str:
    if root.tag.startswith("{"):
        return root.tag.split("}", 1)[0][1:]
    return ""


def _xml_path(path: str, namespace: str) -> str:
    if not namespace:
        return path
    return "/".join(f"{{{namespace}}}{part}" for part in path.split("/"))


def _xml_text(root: ET.Element, path: str, namespace: str) -> str | None:
    node = root.find(_xml_path(path, namespace))
    if node is None or not (node.text or "").strip():
        return None
    return (node.text or "").strip()


def _maven_dependencies(root: ET.Element, namespace: str) -> list[dict[str, Any]]:
    dependencies = []
    for node in root.findall(_xml_path("dependencies/dependency", namespace)):
        group_id = _xml_text(node, "groupId", namespace)
        artifact_id = _xml_text(node, "artifactId", namespace)
        if not group_id or not artifact_id:
            continue
        dependency: dict[str, Any] = {
            "groupId": group_id,
            "artifactId": artifact_id,
            "scope": _xml_text(node, "scope", namespace) or "compile",
        }
        optional_values: dict[str, Any] = {
            "version": _xml_text(node, "version", namespace),
            "type": _xml_text(node, "type", namespace),
        }
        dependency.update({key: value for key, value in optional_values.items() if value})
        optional = _xml_text(node, "optional", namespace)
        if optional:
            dependency["optional"] = optional.lower() == "true"
        dependencies.append(dependency)
    return dependencies
