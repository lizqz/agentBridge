"""Read the optional human layer mapping shipped inside an uploaded project."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .models import JavaClass

NORMALIZED_LAYERS = {
    "entry": "entry",
    "orchestration": "orchestration",
    "business": "business",
    "adaptation": "adaptation",
    "crypto": "adaptation",
    "downstream": "downstream",
    "config": "config",
    "dto": "entry",
    "persistence": "db",
    "db": "db",
}
CODE_SPAN_RE = re.compile(r"`([^`]+)`")


@dataclass(frozen=True)
class MappingRule:
    original_layer: str
    normalized_layer: str
    path_hint: str
    type_names: tuple[str, ...]


class HumanLayerMapping:
    def __init__(
        self,
        rules: list[MappingRule],
        source_name: str | None = None,
    ) -> None:
        self.rules = rules
        self.source_name = source_name

    @classmethod
    def from_project(cls, project_root: Path) -> HumanLayerMapping:
        candidates = sorted(project_root.rglob("LOGICAL_LAYER_MAPPING.md"))
        if not candidates:
            return cls([])
        mapping_file = candidates[0]
        return cls(parse_mapping_markdown(mapping_file), mapping_file.name)

    def label_for(self, java_class: JavaClass) -> str:
        if not self.source_name:
            return "未提供"
        explicit: set[tuple[str, str]] = set()
        path_matches: set[tuple[str, str]] = set()
        source_path = java_class.source_file.lower()
        for rule in self.rules:
            if java_class.simple_name in rule.type_names:
                explicit.add((rule.normalized_layer, rule.original_layer))
            if rule.path_hint and _path_hint_matches(rule.path_hint, source_path):
                path_matches.add((rule.normalized_layer, rule.original_layer))

        matches = explicit or path_matches
        normalized = {item[0] for item in matches}
        if len(normalized) != 1:
            return "人工表未标注" if not matches else "人工表存在冲突"
        normalized_layer = next(iter(normalized))
        original_layers = sorted({item[1] for item in matches})
        if original_layers == [normalized_layer]:
            return normalized_layer
        return f"{normalized_layer}（原表：{'/'.join(original_layers)}）"


def parse_mapping_markdown(path: Path) -> list[MappingRule]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rules: list[MappingRule] = []
    for line in lines:
        if not line.lstrip().startswith("|"):
            continue
        columns = [column.strip() for column in line.strip().strip("|").split("|")]
        if len(columns) < 3:
            continue
        original_layer = columns[0].strip().lower()
        normalized_layer = NORMALIZED_LAYERS.get(original_layer)
        if not normalized_layer:
            continue
        path_hints = CODE_SPAN_RE.findall(columns[1]) or [""]
        type_names = tuple(
            token
            for token in CODE_SPAN_RE.findall(columns[2])
            if re.fullmatch(r"[A-Za-z_$][\w$]*", token)
        )
        for path_hint in path_hints:
            rules.append(
                MappingRule(
                    original_layer=original_layer,
                    normalized_layer=normalized_layer,
                    path_hint=path_hint.lower(),
                    type_names=type_names,
                )
            )
    return rules


def _path_hint_matches(path_hint: str, source_path: str) -> bool:
    parts = [part for part in path_hint.strip("/").split("/") if part]
    if not parts:
        return False
    module_hint = parts[0]
    package_hints = parts[1:]
    source_parts = source_path.split("/")
    module_match = any(part == module_hint or part.endswith("-" + module_hint) for part in source_parts)
    if not module_match:
        return False
    if not package_hints:
        return True
    return all(part in source_parts for part in package_hints)
