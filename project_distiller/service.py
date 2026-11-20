"""End-to-end service entry used by the independent Gradio tab."""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from core.llm import call_chat_completion, get_configured_model

from .ai_analysis import (
    AIAnalysisError,
    AIAnalysisResult,
    LLMCallable,
    analyze_classes_with_ai,
    generate_ai_interpretation,
)
from .archive import ArchiveLimits, safe_extract_zip
from .classifier import classify_classes
from .contract_io import SKELETON_TEMPLATE_SCHEMA, sha256_file, write_contract
from .depends_runner import DependsRunner
from .ground_truth import HumanLayerMapping
from .models import (
    LAYERS,
    ClassResult,
    DistillationReport,
    DistillationSummary,
    JavaClass,
)
from .reporting import write_reports
from .template_extractor import extract_skeleton_template

ProgressCallback = Callable[[float, str], None]
LOGGER = logging.getLogger(__name__)


class ProjectDistiller:
    def __init__(
        self,
        *,
        depends_runner: DependsRunner | None = None,
        archive_limits: ArchiveLimits | None = None,
        llm_callable: LLMCallable | None = None,
    ) -> None:
        self.depends_runner = depends_runner or DependsRunner()
        self.archive_limits = archive_limits or ArchiveLimits()
        self.llm_callable = llm_callable or call_chat_completion

    def analyze_archive(
        self,
        archive_path: str | Path,
        output_dir: str | Path | None = None,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> DistillationReport:
        archive = Path(archive_path).expanduser().resolve()
        destination = (
            Path(output_dir).expanduser().resolve()
            if output_dir
            else Path(tempfile.mkdtemp(prefix="project-distiller-"))
        )
        run_dir = destination / uuid.uuid4().hex
        extraction_dir = run_dir / "source"
        graph_dir = run_dir / "depends-output"
        report_dir = run_dir / "report"
        run_dir.mkdir(parents=True, exist_ok=False)
        started = time.perf_counter()
        LOGGER.info(
            "工程蒸馏开始 archive=%s archiveSizeBytes=%s runDir=%s model=%s",
            archive,
            archive.stat().st_size if archive.is_file() else "-",
            run_dir,
            get_configured_model(),
        )

        classification_degraded = False
        interpretation_degraded = False
        degradation_reason = ""
        try:
            _emit_progress(
                progress_callback,
                0.02,
                "正在校验并安全解压 Java 工程 ZIP",
            )
            project_root = safe_extract_zip(
                archive,
                extraction_dir,
                limits=self.archive_limits,
            )
            _emit_progress(
                progress_callback,
                0.07,
                "已完成解压，正在检查 Java 与 Depends 运行环境",
            )

            def report_depends_progress(granularity: str, phase: str) -> None:
                progress_map = {
                    ("file", "start"): (
                        0.10,
                        "正在提取文件级依赖图（1/2）",
                    ),
                    ("file", "complete"): (
                        0.25,
                        "文件级依赖图已生成（1/2）",
                    ),
                    ("structure", "start"): (
                        0.27,
                        "正在提取类和方法级依赖图（2/2）",
                    ),
                    ("structure", "complete"): (
                        0.45,
                        "类和方法级依赖图已生成（2/2）",
                    ),
                }
                value, description = progress_map[(granularity, phase)]
                _emit_progress(progress_callback, value, description)

            graphs = self.depends_runner.analyze(
                project_root,
                graph_dir,
                progress_callback=report_depends_progress,
            )
            _emit_progress(
                progress_callback,
                0.50,
                (
                    "依赖图校验完成，已覆盖 "
                    f"{len(graphs.classes)} 个生产类"
                ),
            )
            human_mapping = HumanLayerMapping.from_project(project_root)
            _emit_progress(
                progress_callback,
                0.52,
                "正在按包名、类名和依赖方向执行规则核验",
            )
            rule_results = classify_classes(
                graphs.classes,
                graphs.edges,
                human_mapping.label_for,
            )

            def report_ai_progress(
                batch_index: int,
                batch_total: int,
                attempt: int,
                max_attempts: int,
                batch_size: int,
            ) -> None:
                value = 0.55 + ((batch_index - 1) / batch_total) * 0.30
                retry = (
                    f"，本批第 {attempt}/{max_attempts} 次尝试"
                    if attempt > 1
                    else ""
                )
                _emit_progress(
                    progress_callback,
                    value,
                    (
                        f"正在 AI 逐类分析（第 {batch_index} 批/"
                        f"共 {batch_total} 批，本批 {batch_size} 个类{retry}）"
                    ),
                )

            try:
                ai_analysis = analyze_classes_with_ai(
                    project_root,
                    graphs.classes,
                    graphs.edges,
                    llm_callable=self.llm_callable,
                    progress_callback=report_ai_progress,
                )
            except AIAnalysisError as error:
                classification_degraded = True
                degradation_reason = str(error)
                ai_analysis = _degraded_ai_analysis(graphs.classes, error)
                LOGGER.warning(
                    "AI 分层分类不可用，已降级为规则核验 project=%s classes=%d error=%s",
                    project_root,
                    len(graphs.classes),
                    error,
                )
                _emit_progress(
                    progress_callback,
                    0.85,
                    "AI 逐类分析不可用，已改用规则核验结果继续",
                )
            else:
                _emit_progress(
                    progress_callback,
                    0.85,
                    "AI 逐类分析完成，正在与规则结果交叉核验",
                )
            merged_results = _merge_layer_results(rule_results, ai_analysis)

            layer_counts = {layer: 0 for layer in LAYERS}
            for item in merged_results:
                if item.ai_layer:
                    layer_counts[item.ai_layer] += 1
            undetermined = sum(
                item.confidence_status == "无法判断" for item in merged_results
            )
            high_confidence = sum(
                item.verification_status == "高置信度" for item in merged_results
            )
            review_count = len(merged_results) - high_confidence
            summary = DistillationSummary(
                total_classes=len(merged_results),
                layer_counts=layer_counts,
                undetermined_classes=undetermined,
                undetermined_ratio=(
                    undetermined / len(merged_results) if merged_results else 0.0
                ),
                high_confidence_classes=high_confidence,
                review_classes=review_count,
                review_ratio=(
                    review_count / len(merged_results) if merged_results else 0.0
                ),
            )
            project_name = project_root.name or archive.stem
            _emit_progress(
                progress_callback,
                0.89,
                "正在生成专业骨架解读报告",
            )
            interpretation_calls = 0
            if classification_degraded:
                ai_interpretation = _degraded_interpretation(
                    summary, degradation_reason
                )
            else:
                try:
                    ai_interpretation = generate_ai_interpretation(
                        project_name,
                        total_classes=summary.total_classes,
                        layer_counts=summary.layer_counts,
                        review_count=summary.review_classes,
                        class_results=merged_results,
                        llm_callable=self.llm_callable,
                    )
                    interpretation_calls = 1
                except AIAnalysisError as error:
                    interpretation_degraded = True
                    if not degradation_reason:
                        degradation_reason = str(error)
                    ai_interpretation = _degraded_interpretation(summary, error)
                    LOGGER.warning(
                        "AI 架构解读不可用，已改用本地确定性摘要 project=%s error=%s",
                        project_root,
                        error,
                    )
            _emit_progress(
                progress_callback,
                0.94,
                "骨架解读已生成，正在写入报告与模板契约",
            )
        except Exception:
            LOGGER.exception(
                "工程蒸馏失败阶段=依赖图或AI分析 archive=%s runDir=%s durationMs=%.1f",
                archive,
                run_dir,
                (time.perf_counter() - started) * 1000,
            )
            shutil.rmtree(run_dir, ignore_errors=True)
            raise
        warnings = []
        if classification_degraded:
            warnings.append("AI 分层分类整体不可用，已全部采用规则核验层级兜底。")
        if interpretation_degraded:
            warnings.append("AI 架构解读不可用，已改用本地统计摘要。")
        if ai_analysis.failed_classes:
            failed_names = sorted(ai_analysis.failed_classes)
            preview = "、".join(failed_names[:20])
            if len(failed_names) > 20:
                preview += f" 等 {len(failed_names)} 个"
            warnings.append(
                f"{len(failed_names)} 个类未获得 AI 结论，"
                f"已采用规则核验层级兜底：{preview}。"
            )
        if not human_mapping.source_name:
            warnings.append("项目内未找到 LOGICAL_LAYER_MAPPING.md，人工标注对照列显示为“未提供”。")
        report = DistillationReport(
            schema_version="2.0",
            project_name=project_name,
            generated_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            summary=summary,
            classes=merged_results,
            depends_metadata=graphs.metadata,
            ai_interpretation=ai_interpretation,
            ai_metadata={
                "engine": "OpenAI-compatible service via shared core.llm client",
                "model": get_configured_model(),
                "analyzed_classes": len(merged_results),
                "classification_batches": ai_analysis.batch_count,
                "interpretation_calls": interpretation_calls,
                "complete_class_coverage": (
                    len(ai_analysis.decisions) == len(merged_results)
                ),
                "classification_degraded": classification_degraded,
                "interpretation_degraded": interpretation_degraded,
            },
            warnings=warnings,
        )
        try:
            markdown_path, json_path = write_reports(report, report_dir)
            template = extract_skeleton_template(
                project_root=project_root,
                archive_path=archive,
                classes=graphs.classes,
                class_results=merged_results,
                depends_metadata=graphs.metadata,
                human_mapping=human_mapping,
                distillation_report_sha256=sha256_file(json_path),
            )
            template_path = write_contract(
                template,
                schema_path=SKELETON_TEMPLATE_SCHEMA,
                output_path=report_dir / "skeleton-template.v1.json",
            )
        except Exception:
            LOGGER.exception(
                "工程蒸馏失败阶段=依赖图或AI分析 archive=%s runDir=%s durationMs=%.1f",
                archive,
                run_dir,
                (time.perf_counter() - started) * 1000,
            )
            shutil.rmtree(run_dir, ignore_errors=True)
            raise
        report.markdown_path = str(markdown_path)
        report.json_path = str(json_path)
        report.template_path = str(template_path)
        LOGGER.info(
            "工程蒸馏完成 project=%s classes=%d warnings=%d durationMs=%.1f report=%s",
            report.project_name,
            len(merged_results),
            len(warnings),
            (time.perf_counter() - started) * 1000,
            json_path,
        )
        _emit_progress(
            progress_callback,
            0.98,
            "报告与 skeleton-template.v1.json 校验完成",
        )
        return report


def analyze_project_archive(
    archive_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    jar_path: str | Path | None = None,
    llm_callable: LLMCallable | None = None,
    progress_callback: ProgressCallback | None = None,
) -> DistillationReport:
    """Convenience API for the Gradio callback."""

    runner = DependsRunner(jar_path=jar_path)
    return ProjectDistiller(
        depends_runner=runner,
        llm_callable=llm_callable,
    ).analyze_archive(
        archive_path,
        output_dir,
        progress_callback=progress_callback,
    )


def analyze_project_zip(
    zip_path: str | Path,
    *,
    output_root: str | Path | None = None,
    jar_path: str | Path | None = None,
    llm_callable: LLMCallable | None = None,
    progress_callback: ProgressCallback | None = None,
) -> DistillationReport:
    """Stable web-facing name for the ZIP analysis workflow."""

    return analyze_project_archive(
        zip_path,
        output_root,
        jar_path=jar_path,
        llm_callable=llm_callable,
        progress_callback=progress_callback,
    )


def _degraded_ai_analysis(
    classes: list[JavaClass], error: Exception
) -> AIAnalysisResult:
    reason = f"AI 分析不可用：{error}"
    return AIAnalysisResult(
        decisions={},
        batch_count=0,
        failed_classes={item.qualified_name: reason for item in classes},
    )


def _degraded_interpretation(
    summary: DistillationSummary, error: Exception | str
) -> str:
    return (
        "AI 架构解读不可用，已保留规则核验与逐类结论。"
        f"本次共分析 {summary.total_classes} 个生产类，"
        f"其中 {summary.high_confidence_classes} 个为高置信度，"
        f"{summary.review_classes} 个建议人工复核。"
        f"（原因：{error}）"
    )


def _merge_layer_results(
    rule_results: list[ClassResult],
    ai_analysis: AIAnalysisResult,
) -> list[ClassResult]:
    merged_results: list[ClassResult] = []
    for rule_result in rule_results:
        ai_decision = ai_analysis.decisions.get(rule_result.class_name)
        if ai_decision is None:
            failure = ai_analysis.failed_classes.get(
                rule_result.class_name, "AI 未返回结论"
            )
            lowered = failure.lower()
            if "timed out" in lowered or "timeout" in lowered:
                verification_status = "AI 未分析（超时）"
            elif "不可用" in failure:
                verification_status = "AI 未分析（服务不可用）"
            else:
                verification_status = "AI 未分析"
            merged_results.append(
                replace(
                    rule_result,
                    ai_layer=rule_result.layer,
                    ai_rationale=(
                        f"AI 未分析（{failure}），已采用规则核验层级"
                        + (
                            f"：{rule_result.rationale}"
                            if rule_result.rationale
                            else ""
                        )
                    ),
                    verification_status=verification_status,
                )
            )
            continue
        verification_status = (
            "高置信度"
            if rule_result.layer == ai_decision.layer
            else "存在分歧，建议人工复核"
        )
        merged_results.append(
            replace(
                rule_result,
                ai_layer=ai_decision.layer,
                ai_rationale=ai_decision.rationale,
                verification_status=verification_status,
            )
        )
    return merged_results


def _emit_progress(
    callback: ProgressCallback | None,
    value: float,
    description: str,
) -> None:
    if callback is not None:
        callback(value, description)
