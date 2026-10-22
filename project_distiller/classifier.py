"""Priority-ordered, non-weighted seven-layer classifier."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .models import LAYERS, ClassResult, DependencyEdge, JavaClass

ANNOTATION_LAYERS: dict[str, tuple[str, ...]] = {
    "Controller": ("entry",),
    "RestController": ("entry",),
    "WebServlet": ("entry",),
    "InterfaceLayer": ("entry",),
    "ApplicationLayer": ("orchestration",),
    "Service": ("business",),
    "DomainLayer": ("business",),
    "Adapter": ("adaptation",),
    "Repository": ("db",),
    "Entity": ("db",),
    "FeignClient": ("downstream",),
    "Configuration": ("config",),
    "ConfigurationProperties": ("config",),
    "SpringBootApplication": ("config",),
    "InfrastructureLayer": ("adaptation", "downstream", "config", "db"),
}

PACKAGE_LAYERS: dict[str, tuple[str, ...]] = {
    "entry": ("entry",),
    "controller": ("entry",),
    "web": ("entry",),
    "rest": ("entry",),
    "endpoint": ("entry",),
    "inbound": ("entry",),
    "api": ("entry",),
    "dto": ("entry",),
    "in": ("entry",),
    "out": ("entry",),
    "orchestration": ("orchestration",),
    "application": ("orchestration",),
    "usecase": ("orchestration",),
    "interact": ("orchestration",),
    "impl": ("orchestration",),
    "business": ("business",),
    "domain": ("business",),
    "manager": ("business",),
    "core": ("business",),
    "adaptation": ("adaptation",),
    "adapter": ("adaptation",),
    "converter": ("adaptation",),
    "codec": ("adaptation",),
    "format": ("adaptation",),
    "utils": ("adaptation",),
    "util": ("adaptation",),
    "constent": ("adaptation",),
    "constant": ("adaptation",),
    "crypto": ("adaptation",),
    "downstream": ("downstream",),
    "outbound": ("downstream",),
    "esb": ("downstream",),
    "remote": ("downstream",),
    "external": ("downstream",),
    "config": ("config",),
    "configuration": ("config",),
    "wiring": ("config",),
    "boot": ("config",),
    "db": ("db",),
    "db2": ("db",),
    "persistence": ("db",),
    "repository": ("db",),
    "dao": ("db",),
    "mapper": ("db",),
    "entity": ("db",),
}

SUFFIX_LAYERS: tuple[tuple[str, str], ...] = (
    ("ClientInterceptor", "downstream"),
    ("ServerInterceptor", "entry"),
    ("Controller", "entry"),
    ("Endpoint", "entry"),
    ("Listener", "entry"),
    ("GatewayServer", "entry"),
    ("Server", "entry"),
    ("Router", "entry"),
    ("Handler", "entry"),
    ("Filter", "entry"),
    ("Job", "entry"),
    ("UseCase", "orchestration"),
    ("Facade", "orchestration"),
    ("InteractImpl", "orchestration"),
    ("ApplicationService", "orchestration"),
    ("Impl", "orchestration"),
    ("Manager", "business"),
    ("BizProcessor", "business"),
    ("Processor", "business"),
    ("Policy", "business"),
    ("DomainService", "business"),
    ("Adapter", "adaptation"),
    ("Converter", "adaptation"),
    ("Codec", "adaptation"),
    ("Formatter", "adaptation"),
    ("Assembler", "adaptation"),
    ("Util", "adaptation"),
    ("Client", "downstream"),
    ("Connector", "downstream"),
    ("Backend", "downstream"),
    ("Configuration", "config"),
    ("Config", "config"),
    ("Construct", "config"),
    ("Properties", "config"),
    ("Repository", "db"),
    ("Dao", "db"),
    ("Mapper", "db"),
    ("Entity", "db"),
    ("Record", "db"),
)


@dataclass(frozen=True)
class RuleDecision:
    candidates: frozenset[str]
    evidence: tuple[str, ...]


def classify_classes(
    classes: Iterable[JavaClass],
    edges: Iterable[DependencyEdge],
    human_annotation: Callable[[JavaClass], str] | None = None,
) -> list[ClassResult]:
    class_list = sorted(classes, key=lambda item: item.qualified_name)
    edge_list = list(edges)
    results: dict[str, ClassResult] = {}

    for java_class in class_list:
        decision = _annotation_decision(java_class)
        if decision.candidates:
            results[java_class.qualified_name] = _to_result(
                java_class, "显式注解", decision, human_annotation
            )
            continue

        decision = _package_decision(java_class)
        if decision.candidates:
            results[java_class.qualified_name] = _to_result(
                java_class, "精确包名", decision, human_annotation
            )
            continue

        decision = _suffix_decision(java_class)
        if decision.candidates:
            results[java_class.qualified_name] = _to_result(
                java_class, "类名后缀", decision, human_annotation
            )

    # Dependency fallback only sees earlier, certain decisions. Re-run because one
    # dependency inference can make evidence available to another class.
    for _ in range(len(class_list)):
        changed = False
        known_layers = {
            name: result.layer
            for name, result in results.items()
            if result.confidence_status == "确定" and result.layer
        }
        for java_class in class_list:
            if java_class.qualified_name in results:
                continue
            decision = _dependency_decision(java_class, edge_list, known_layers)
            if len(decision.candidates) == 1:
                results[java_class.qualified_name] = _to_result(
                    java_class, "依赖方向", decision, human_annotation
                )
                changed = True
        if not changed:
            break

    known_layers = {
        name: result.layer
        for name, result in results.items()
        if result.confidence_status == "确定" and result.layer
    }
    for java_class in class_list:
        if java_class.qualified_name in results:
            continue
        dependency_decision = _dependency_decision(java_class, edge_list, known_layers)
        if len(dependency_decision.candidates) > 1:
            candidates = "、".join(sorted(dependency_decision.candidates))
            rationale = f"依赖方向证据打平（{candidates}）：" + "；".join(
                dependency_decision.evidence
            )
        elif dependency_decision.evidence:
            rationale = "依赖方向证据不足：" + "；".join(dependency_decision.evidence)
        else:
            rationale = "未命中注解、精确包名或类名后缀，依赖图也无唯一结论。"
        results[java_class.qualified_name] = ClassResult(
            class_name=java_class.qualified_name,
            layer=None,
            rationale=rationale,
            confidence_status="无法判断",
            human_annotation=human_annotation(java_class) if human_annotation else "未提供",
            source_file=java_class.source_file,
            rule_stage=None,
        )

    return [results[item.qualified_name] for item in class_list]


def _annotation_decision(java_class: JavaClass) -> RuleDecision:
    candidates: set[str] = set()
    evidence: list[str] = []
    for annotation in java_class.annotations:
        qualified_name, _, arguments = annotation.partition("(")
        name = qualified_name.rsplit(".", 1)[-1]
        if qualified_name == "org.mapstruct.Mapper":
            candidates.add("adaptation")
            evidence.append(f"@{annotation}")
        elif qualified_name == "org.apache.ibatis.annotations.Mapper":
            candidates.add("db")
            evidence.append(f"@{annotation}")
        elif name == "Mapper":
            candidates.update({"adaptation", "db"})
            evidence.append(f"@{annotation} 缺少可区分的全限定类型")
        elif name in ANNOTATION_LAYERS:
            candidates.update(ANNOTATION_LAYERS[name])
            evidence.append(f"@{annotation}")
        if name in {"Layer", "ArchitecturalLayer"} and arguments:
            normalized_arguments = arguments.rstrip(")").lower()
            matched = [layer for layer in LAYERS if re.search(rf"\b{layer}\b", normalized_arguments)]
            candidates.update(matched)
            if matched:
                evidence.append(f"@{annotation}")
    return RuleDecision(frozenset(candidates), tuple(evidence))


def _package_decision(java_class: JavaClass) -> RuleDecision:
    candidates: set[str] = set()
    evidence: list[str] = []
    for segment in java_class.package_name.lower().split("."):
        matched = PACKAGE_LAYERS.get(segment)
        if matched:
            candidates.update(matched)
            evidence.append(f"包段 {segment}")
    return RuleDecision(frozenset(candidates), tuple(evidence))


def _suffix_decision(java_class: JavaClass) -> RuleDecision:
    candidates: set[str] = set()
    evidence: list[str] = []
    for suffix, layer in SUFFIX_LAYERS:
        if java_class.simple_name.endswith(suffix):
            candidates.add(layer)
            evidence.append(f"后缀 *{suffix}")
    return RuleDecision(frozenset(candidates), tuple(evidence))


def _dependency_decision(
    java_class: JavaClass,
    edges: list[DependencyEdge],
    known_layers: dict[str, str],
) -> RuleDecision:
    outgoing = [edge for edge in edges if edge.source == java_class.qualified_name]
    incoming = [edge for edge in edges if edge.target == java_class.qualified_name]
    outgoing_layers = {known_layers[edge.target] for edge in outgoing if edge.target in known_layers}
    incoming_layers = {known_layers[edge.source] for edge in incoming if edge.source in known_layers}
    candidates: set[str] = set()
    evidence: list[str] = []

    created_layers = {
        known_layers[edge.target]
        for edge in outgoing
        if edge.target in known_layers and "Create" in edge.types
    }
    if len(created_layers) >= 2:
        candidates.add("config")
        evidence.append(f"创建了 {len(created_layers)} 个已知层级的对象")

    if not incoming_layers and outgoing_layers & {
        "orchestration",
        "business",
        "adaptation",
        "downstream",
    }:
        candidates.add("entry")
        evidence.append(f"无已知上游，主动依赖 {sorted(outgoing_layers)}")

    if "entry" in incoming_layers and "business" in outgoing_layers:
        candidates.add("orchestration")
        evidence.append("被 entry 依赖且向 business 传递调用")

    if incoming_layers & {"entry", "orchestration"} and outgoing_layers & {
        "adaptation",
        "downstream",
        "db",
    }:
        candidates.add("business")
        evidence.append(
            f"上游包含 {sorted(incoming_layers)}，下游包含 {sorted(outgoing_layers)}"
        )

    if incoming_layers & {"entry", "orchestration", "business"} and not outgoing_layers:
        candidates.update({"adaptation", "downstream", "db"})
        evidence.append("只被上层依赖，但图上无法区分 adaptation/downstream/db")

    if not candidates and (incoming_layers or outgoing_layers):
        evidence.append(f"已知入边 {sorted(incoming_layers)}，已知出边 {sorted(outgoing_layers)}")
    return RuleDecision(frozenset(candidates), tuple(evidence))


def _to_result(
    java_class: JavaClass,
    stage: str,
    decision: RuleDecision,
    human_annotation: Callable[[JavaClass], str] | None,
) -> ClassResult:
    annotation = human_annotation(java_class) if human_annotation else "未提供"
    evidence = "、".join(dict.fromkeys(decision.evidence))
    if len(decision.candidates) == 1:
        layer = next(iter(decision.candidates))
        return ClassResult(
            class_name=java_class.qualified_name,
            layer=layer,
            rationale=f"{stage}命中：{evidence}",
            confidence_status="确定",
            human_annotation=annotation,
            source_file=java_class.source_file,
            rule_stage=stage,
        )
    candidates = "、".join(sorted(decision.candidates))
    return ClassResult(
        class_name=java_class.qualified_name,
        layer=None,
        rationale=f"{stage}规则打平（{candidates}）：{evidence}",
        confidence_status="无法判断",
        human_annotation=annotation,
        source_file=java_class.source_file,
        rule_stage=stage,
    )
