"""Independent Gradio tab for Java project skeleton distillation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import gradio as gr

from project_distiller import DistillationError, analyze_project_archive

RESULT_HEADERS = [
    "类名",
    "AI 初步判断（层级 + 具体理由）",
    "规则核验判断（层级 + 依据）",
    "交叉核验状态",
    "人工标注对照",
]
PROJECT_DISTILLER_PROGRESS = gr.Progress()


def run_project_distillation(
    archive_path: str | None,
    *,
    project_root: str | Path,
    progress: Any = PROJECT_DISTILLER_PROGRESS,
    llm_callable: Any | None = None,
) -> tuple[str, str, list[list[str]], Any]:
    """Analyze one uploaded archive and reset stale UI state on every failure."""

    if not archive_path:
        return (
            "**分析失败：请先上传 .zip 格式的 Java 项目源码压缩包。**",
            "",
            [],
            gr.update(value=None, interactive=False),
        )

    output_root = Path(project_root) / "generated" / "project-distiller-runs"
    try:
        progress(0.01, desc="正在准备骨架分析")
        analysis_kwargs: dict[str, Any] = {"output_dir": output_root}
        if llm_callable is not None:
            analysis_kwargs["llm_callable"] = llm_callable
        analysis_kwargs["progress_callback"] = lambda value, description: progress(
            value,
            desc=description,
        )
        report = analyze_project_archive(archive_path, **analysis_kwargs)
    except DistillationError as error:
        return (
            f"**分析失败：** {error}",
            "",
            [],
            gr.update(value=None, interactive=False),
        )
    except Exception as error:  # noqa: BLE001 - keep the browser error actionable
        return (
            f"**分析失败：发生未预期错误。** {error}",
            "",
            [],
            gr.update(value=None, interactive=False),
        )

    status = f"**分析完成。** {report.summary.display_text()}"
    if report.warnings:
        status += "\n\n" + "\n".join(f"- {warning}" for warning in report.warnings)
    progress(1, desc="AI 逐类分析、规则交叉核验和骨架解读已完成")
    return (
        status,
        report.ai_interpretation,
        report.ai_review_rows(),
        gr.update(value=report.template_path, interactive=True),
    )


def build_project_distiller_tab(project_root: str | Path) -> None:
    """Register the project distiller as a top-level sibling tab."""

    with gr.Tab("项目骨架蒸馏"):
        with gr.Row():
            archive = gr.File(
                label="上传 Java 项目源码 ZIP",
                file_types=[".zip"],
                type="filepath",
                scale=4,
                elem_classes=["compact-upload"],
            )
            analyze_button = gr.Button("开始分析", variant="primary", scale=1)

        summary = gr.Markdown("**等待上传 Java 项目源码压缩包。**")
        ai_interpretation = gr.Markdown(
            "",
            label="AI 骨架解读报告",
            elem_id="project-distiller-ai-reading",
        )
        results = gr.Dataframe(
            value=[],
            headers=RESULT_HEADERS,
            datatype=["str"] * len(RESULT_HEADERS),
            type="array",
            label="分类结果",
            elem_id="project-distiller-results",
            height=560,
            interactive=False,
            wrap=True,
            column_widths=["22%", "29%", "29%", "12%", "8%"],
        )
        download = gr.DownloadButton(
            "下载骨架模板 JSON",
            value=None,
            variant="secondary",
            interactive=False,
        )

        def run_with_progress(
            uploaded: str | None,
            progress: gr.Progress = PROJECT_DISTILLER_PROGRESS,
        ) -> tuple[str, str, list[list[str]], Any]:
            return run_project_distillation(
                uploaded,
                project_root=project_root,
                progress=progress,
            )

        analyze_button.click(
            run_with_progress,
            inputs=[archive],
            outputs=[summary, ai_interpretation, results, download],
            api_name="analyze_project_skeleton",
        )
