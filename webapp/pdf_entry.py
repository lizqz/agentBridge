"""PDF 入口开关与编排。

对外只暴露：
- pdf_entry_enabled(): 读取 DOCUMENT_PDF_ENTRY，默认关闭；
- prepare_pdf_document(): 探测 -> 转换 -> 完整性校验（必要时双通道补偿后复校），
  仍未达标抛 PdfEntryRejected。

这些函数内部按需导入 PyMuPDF/pdf2docx 相关模块，保证开关关闭时
docx-only 部署不依赖 PDF 相关三方库。
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FLAG_ENV = "DOCUMENT_PDF_ENTRY"
_TRUE_VALUES = {"1", "true", "yes", "on"}

LOGGER = logging.getLogger(__name__)


class PdfEntryRejected(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class PreparedPdfDocument:
    source_path: Path
    source_sha256: str
    document_path: Path
    cache_dir: Path
    cache_hit: bool
    probe: dict[str, Any]
    completeness: dict[str, Any]
    repair: dict[str, Any] = field(default_factory=dict)


def pdf_entry_enabled() -> bool:
    return os.getenv(FLAG_ENV, "").strip().lower() in _TRUE_VALUES


def require_pdf_entry() -> None:
    if not pdf_entry_enabled():
        raise PdfEntryRejected(
            "PDF_ENTRY_DISABLED",
            "PDF 入口当前未启用，请上传 .docx 文件。",
            status_code=415,
        )


def prepare_pdf_document(
    pdf_path: str | Path,
    *,
    cache_root: str | Path | None = None,
) -> PreparedPdfDocument:
    require_pdf_entry()
    source = Path(pdf_path).resolve()
    if not source.is_file():
        raise PdfEntryRejected(
            "PDF_NOT_FOUND",
            "PDF 文件不存在或已被移除。",
            status_code=400,
        )

    from webapp.pdf_completeness import verify_pdf_against_docx
    from webapp.pdf_conversion import PdfConversionError, convert_pdf_to_docx
    from webapp.pdf_probe import probe_pdf

    probe = probe_pdf(source)
    if not probe.ok:
        raise PdfEntryRejected(
            probe.rejection_code or "PDF_REJECTED",
            probe.rejection_message or "PDF 不符合自动转换条件。",
        )

    try:
        conversion = convert_pdf_to_docx(source, cache_root=cache_root)
    except PdfConversionError as error:
        raise PdfEntryRejected(error.code, error.message, status_code=error.status_code) from error

    try:
        report = verify_pdf_against_docx(
            source,
            conversion.path,
            output_path=conversion.cache_dir / "completeness.before.json",
        )
    except Exception as error:  # 校验失败必须 fail closed
        LOGGER.exception("PDF 完整性校验执行失败 source=%s", source.name)
        raise PdfEntryRejected(
            "PDF_COMPLETENESS_CHECK_FAILED",
            f"PDF 完整性校验失败：{error}。请改用 .docx 上传。",
        ) from error

    document_path = conversion.path
    repair: dict[str, Any] = {}
    if report.verdict == "fail":
        # 第一通道不达标：用 PyMuPDF 第二通道补偿，补偿后必须重新校验，
        # verdict 不再为 fail 才放行；补偿异常回退原始转换产物。
        repair, document_path, report = _repair_and_verify(source, conversion, report)

    if report.verdict == "fail":
        LOGGER.warning(
            "PDF 完整性校验未通过 source=%s repaired=%s metrics=%s issues=%s",
            source.name,
            bool(repair),
            report.metrics,
            [issue.get("code") for issue in report.issues if issue.get("severity") == "fail"],
        )
        raise PdfEntryRejected(report.primary_error_code(), report.summary_message())

    LOGGER.info(
        "PDF 入口校验通过 source=%s verdict=%s cacheHit=%s repaired=%s metrics=%s",
        source.name,
        report.verdict,
        conversion.cache_hit,
        bool(repair),
        report.metrics,
    )
    return PreparedPdfDocument(
        source_path=source,
        source_sha256=conversion.source_sha256 or _sha256_file(source),
        document_path=document_path,
        cache_dir=conversion.cache_dir,
        cache_hit=conversion.cache_hit,
        probe=probe.as_dict(),
        completeness=report.to_dict(),
        repair=repair,
    )


def _repair_and_verify(
    source: Path,
    conversion: Any,
    before: Any,
) -> tuple[dict[str, Any], Path, Any]:
    """双通道补偿 + 复校。补偿失败回退原始转换产物（仍按 fail 处理）。"""
    from webapp.pdf_completeness import verify_pdf_against_docx
    from webapp.pdf_repair import (
        REPAIR_MANIFEST_NAME,
        REPAIRED_DOCX_NAME,
        load_cached_repair,
        repair_pdf_document,
    )

    cache_dir = conversion.cache_dir
    repaired_path = cache_dir / REPAIRED_DOCX_NAME
    manifest_path = cache_dir / REPAIR_MANIFEST_NAME
    try:
        result = load_cached_repair(cache_dir, conversion.path)
        if result is None:
            result = repair_pdf_document(
                source,
                conversion.path,
                repaired_path,
                report_path=manifest_path,
            )
    except Exception as error:
        LOGGER.exception("PDF 内容补偿失败，回退原始转换产物 source=%s", source.name)
        repaired_path.unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
        raise PdfEntryRejected(
            "PDF_REPAIR_FAILED",
            f"PDF 内容补偿失败：{error}。请改用 .docx 上传。",
        ) from error

    pending = result.report.get("pendingConfirmations") or []
    LOGGER.info(
        "PDF 内容补偿 source=%s repaired=%s cacheHit=%s durationMs=%.1f summary=%s pending=%d",
        source.name,
        result.repaired,
        result.cache_hit,
        result.duration_ms,
        result.report.get("summary"),
        len(pending),
    )
    if pending:
        LOGGER.warning(
            "PDF 补偿存在待确认片段 source=%s count=%d",
            source.name,
            len(pending),
        )

    if not result.repaired:
        return result.report, conversion.path, before

    try:
        after = verify_pdf_against_docx(
            source,
            result.path,
            output_path=cache_dir / "completeness.json",
        )
    except Exception as error:
        LOGGER.exception("PDF 补偿后复校失败 source=%s", source.name)
        raise PdfEntryRejected(
            "PDF_COMPLETENESS_CHECK_FAILED",
            f"PDF 完整性校验失败：{error}。请改用 .docx 上传。",
        ) from error
    return result.report, result.path, after


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
