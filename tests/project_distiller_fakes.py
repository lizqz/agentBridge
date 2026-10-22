from __future__ import annotations

import json
from typing import Any


class DeterministicProjectDistillerLLM:
    """Offline model double that honors the production JSON contracts."""

    def __init__(self) -> None:
        self.classification_payloads: list[dict[str, Any]] = []
        self.architecture_fit_payloads: list[dict[str, Any]] = []
        self.interpretation_payloads: list[dict[str, Any]] = []

    def __call__(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        payload = json.loads(messages[-1]["content"])
        if "batchId" in payload:
            self.classification_payloads.append(payload)
            return {
                "requestId": payload["requestId"],
                "batchId": payload["batchId"],
                "results": [self._classify(item) for item in payload["classes"]],
            }

        if "localSummary" in payload:
            self.architecture_fit_payloads.append(payload)
            return {
                "requestId": payload["requestId"],
                "applicability": "适用",
                "detectedStyle": "以接口接入、流程编排和外部系统适配为中心的分层架构",
                "rationale": "多数类的职责能够自然映射到接口适配七层，未发现整体性勉强归类。",
                "evidence": ["项目同时包含入口、编排、适配和下游调用职责。"],
                "limitations": ["结论只基于静态源码和 Depends 依赖图。"],
            }

        self.interpretation_payloads.append(payload)
        facts = payload["verifiedFacts"]
        return {
            "requestId": payload["requestId"],
            "overview": "这个项目将对外接入、流程组织、业务处理和外部资源分开，职责边界比较清楚。",
            "layerResponsibilities": [
                {
                    "layer": layer,
                    "responsibility": f"{layer} 层承担该分组中已识别类的共同职责。",
                }
                for layer in facts["nonemptyLayers"]
            ],
            "adaptationGuidance": (
                "adaptation 层集中承载随项目或渠道变化的字段、"
                "格式和协议适配，换新项目时通常需要重新开发或调整。"
            ),
            "reuseGuidance": (
                "entry 和 orchestration 层的结构可作为通用骨架复用，"
                "但复用前仍需核对对外入口和内部流程是否一致。"
            ),
        }

    @staticmethod
    def _classify(item: dict[str, Any]) -> dict[str, str]:
        class_name = item["className"]
        package_parts = item["packageName"].lower().split(".")
        simple_name = class_name.rsplit(".", 1)[-1]
        layer = _fake_layer(package_parts, simple_name)
        outgoing = item["outgoingDependencies"]
        if outgoing:
            first = outgoing[0]
            evidence = f"依赖 {first['target']} 并出现 {'/'.join(first['types'])} 关系"
        else:
            evidence = f"源码位于 {item['packageName']} 包并定义了该包的核心职责"
        return {
            "className": class_name,
            "layer": layer,
            "rationale": f"{simple_name} {evidence}，因此初步归入 {layer} 层。",
        }


def _fake_layer(package_parts: list[str], simple_name: str) -> str:
    package_rules = (
        ({"controller", "api", "in", "out", "filter", "job"}, "entry"),
        ({"impl", "orchestration"}, "orchestration"),
        ({"manager", "business", "excep"}, "business"),
        ({"utils", "constent", "adaptation"}, "adaptation"),
        ({"esb", "downstream"}, "downstream"),
        ({"config", "boot"}, "config"),
        ({"db", "db2", "mapper", "entity"}, "db"),
    )
    for names, layer in package_rules:
        if names.intersection(package_parts):
            return layer
    suffix_rules = (
        (("ClientInterceptor", "Client"), "downstream"),
        (("ServerInterceptor", "Server", "Router", "Handler"), "entry"),
        (("Codec", "Adapter", "Converter", "Util"), "adaptation"),
        (("Config", "Configuration", "Construct"), "config"),
        (("Mapper", "Repository", "Entity"), "db"),
    )
    for suffixes, layer in suffix_rules:
        if simple_name.endswith(suffixes):
            return layer
    return "business"
