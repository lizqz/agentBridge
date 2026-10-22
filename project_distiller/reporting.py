"""Markdown and JSON report writers."""

from __future__ import annotations

import json
from pathlib import Path

from .models import LAYERS, DistillationReport


def write_reports(report: DistillationReport, output_dir: str | Path) -> tuple[Path, Path]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "project-distillation-report.json"
    markdown_path = destination / "project-distillation-report.md"
    json_path.write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return markdown_path, json_path


def render_markdown(report: DistillationReport) -> str:
    summary = report.summary
    lines = [
        "# 项目骨架蒸馏报告",
        "",
        f"- 项目：`{_escape_inline(report.project_name)}`",
        f"- 生成时间：`{report.generated_at}`",
        "",
    ]
    if report.ai_interpretation:
        lines.extend([report.ai_interpretation.rstrip(), ""])
    lines.extend(
        [
        "## 交叉核验汇总",
        "",
        f"- 总类数：{summary.total_classes}",
        f"- 高置信度：{summary.high_confidence_classes}",
        (
            f"- 存在分歧，建议人工复核：{summary.review_classes} "
            f"({summary.review_ratio:.1%})"
        ),
        (
            f"- 规则无法判断：{summary.undetermined_classes} "
            f"({summary.undetermined_ratio:.1%})"
        ),
        "- 各层数量：" + "，".join(
            f"{layer}={summary.layer_counts[layer]}" for layer in LAYERS
        ),
        "",
        "## 分类结果",
        "",
        (
            "| 类名 | AI 初步层级 | AI 判断理由 | 规则核验层级 | "
            "规则依据 | 交叉核验 | 人工标注对照 | 源文件 |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for item in report.classes:
        lines.append(
            "| "
            + " | ".join(
                _escape_table(value)
                for value in (
                    item.class_name,
                    item.ai_layer or "AI 未返回结论",
                    item.ai_rationale,
                    item.layer or "无法判断",
                    item.rationale,
                    item.verification_status,
                    item.human_annotation,
                    item.source_file,
                )
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Depends 解析元数据",
            "",
            "```json",
            json.dumps(report.depends_metadata, ensure_ascii=False, indent=2),
            "```",
            "",
            "## AI 运行元数据",
            "",
            "```json",
            json.dumps(report.ai_metadata, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    if report.warnings:
        lines.extend(["", "## 警告", ""])
        lines.extend(f"- {warning}" for warning in report.warnings)
    return "\n".join(lines) + "\n"


def _escape_inline(value: str) -> str:
    return value.replace("`", "\\`")


def _escape_table(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", "<br>")
