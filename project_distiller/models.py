"""Data contracts shared by the backend and the Gradio adapter."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

LAYERS = (
    "entry",
    "orchestration",
    "business",
    "adaptation",
    "downstream",
    "config",
    "db",
)


@dataclass(frozen=True)
class DependencyEdge:
    source: str
    target: str
    types: tuple[str, ...]


@dataclass(frozen=True)
class JavaClass:
    qualified_name: str
    simple_name: str
    package_name: str
    source_file: str
    annotations: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClassResult:
    class_name: str
    layer: str | None
    rationale: str
    confidence_status: str
    human_annotation: str
    source_file: str
    rule_stage: str | None = None
    ai_layer: str | None = None
    ai_rationale: str = ""
    verification_status: str = "未交叉核验"

    def as_row(self) -> list[str]:
        """Return the original rule-only row kept for API compatibility."""

        return [
            self.class_name,
            self.layer or "无法判断",
            self.rationale,
            self.confidence_status,
            self.human_annotation,
        ]

    def ai_review_row(self) -> list[str]:
        """Return the AI-first row shown in the project distiller UI."""

        ai_decision = self.ai_layer or "AI 未返回结论"
        if self.ai_rationale:
            ai_decision += f"：{self.ai_rationale}"
        rule_decision = self.layer or "无法判断"
        if self.rationale:
            rule_decision += f"：{self.rationale}"
        return [
            self.class_name,
            ai_decision,
            rule_decision,
            self.verification_status,
            self.human_annotation,
        ]


@dataclass(frozen=True)
class DistillationSummary:
    total_classes: int
    layer_counts: dict[str, int]
    undetermined_classes: int
    undetermined_ratio: float
    high_confidence_classes: int = 0
    review_classes: int = 0
    review_ratio: float = 0.0

    def display_text(self) -> str:
        counts = "、".join(f"{layer}: {self.layer_counts[layer]}" for layer in LAYERS)
        return (
            f"总类数：{self.total_classes} | AI 分层：{counts} | "
            f"高置信度：{self.high_confidence_classes} | "
            f"需人工复核：{self.review_classes}（{self.review_ratio:.1%}） | "
            f"规则无法判断：{self.undetermined_classes}（{self.undetermined_ratio:.1%}）"
        )


@dataclass
class DistillationReport:
    schema_version: str
    project_name: str
    generated_at: str
    summary: DistillationSummary
    classes: list[ClassResult]
    depends_metadata: dict[str, Any]
    ai_interpretation: str = ""
    ai_metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    markdown_path: str | None = None
    json_path: str | None = None
    template_path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("markdown_path", None)
        data.pop("json_path", None)
        data.pop("template_path", None)
        return data

    def table_rows(self) -> list[list[str]]:
        """Return the legacy five-column rule-only table."""

        return [item.as_row() for item in self.classes]

    def ai_review_rows(self) -> list[list[str]]:
        return [item.ai_review_row() for item in self.classes]

    def summary_markdown(self) -> str:
        return self.summary.display_text()
