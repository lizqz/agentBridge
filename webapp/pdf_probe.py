"""PDF 入口的前置探测：加密、文本层、页数与体积。

只做只读检查，不做转换，供上传入口在落盘后立即调用。
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from pathlib import Path

import fitz

DEFAULT_MAX_PAGES = 200
DEFAULT_MAX_BYTES = 100 * 1024 * 1024
MIN_CHARS_PER_PAGE = 50
MAX_IMAGE_AREA_RATIO = 0.7
MAX_SAMPLED_PAGES = 12

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class PdfProbe:
    pages: int
    encrypted: bool
    median_chars_per_page: int
    image_area_ratio: float
    sampled_pages: int
    rejection_code: str | None = None
    rejection_message: str | None = None

    @property
    def ok(self) -> bool:
        return self.rejection_code is None

    def as_dict(self) -> dict[str, object]:
        return {
            "pages": self.pages,
            "encrypted": self.encrypted,
            "medianCharsPerPage": self.median_chars_per_page,
            "imageAreaRatio": round(self.image_area_ratio, 4),
            "sampledPages": self.sampled_pages,
            "rejectionCode": self.rejection_code,
            "rejectionMessage": self.rejection_message,
        }


def probe_pdf(
    path: str | Path,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> PdfProbe:
    """检查 PDF 是否适合自动转换。不合格时通过 rejection_code 返回原因。"""
    pdf_path = Path(path)
    size = pdf_path.stat().st_size
    if size > max_bytes:
        return _reject(
            "PDF_TOO_LARGE",
            f"PDF 体积超过 {max_bytes // (1024 * 1024)}MB，请拆分后重试。",
            pages=0,
        )

    try:
        with fitz.open(pdf_path) as document:
            if document.needs_pass or document.is_encrypted:
                return _reject(
                    "PDF_ENCRYPTED",
                    "PDF 已加密，无法解析。请提供未加密版本，或用 Word 另存为 .docx。",
                    pages=document.page_count,
                    encrypted=True,
                )
            pages = document.page_count
            if pages <= 0:
                return _reject(
                    "PDF_CORRUPTED",
                    "PDF 未包含任何页面，请检查文件是否完整。",
                    pages=0,
                )
            if pages > max_pages:
                return _reject(
                    "PDF_TOO_MANY_PAGES",
                    f"PDF 页数超过 {max_pages} 页，请拆分后重试。",
                    pages=pages,
                )

            samples = _sample_pages(pages)
            char_counts: list[int] = []
            image_ratios: list[float] = []
            for page_index in samples:
                page = document.load_page(page_index)
                text = page.get_text("text") or ""
                char_counts.append(len(_WHITESPACE_RE.sub("", text)))
                image_ratios.append(_image_area_ratio(page))
    except Exception as error:  # noqa: BLE001 - 损坏文件可能抛任意异常
        return _reject(
            "PDF_CORRUPTED",
            f"PDF 无法打开或已损坏：{error}",
            pages=0,
        )

    median_chars = int(statistics.median(char_counts)) if char_counts else 0
    median_image_ratio = (
        float(statistics.median(image_ratios)) if image_ratios else 0.0
    )
    if median_chars < MIN_CHARS_PER_PAGE or (
        median_image_ratio > MAX_IMAGE_AREA_RATIO and median_chars < 200
    ):
        return PdfProbe(
            pages=pages,
            encrypted=False,
            median_chars_per_page=median_chars,
            image_area_ratio=median_image_ratio,
            sampled_pages=len(samples),
            rejection_code="PDF_NO_TEXT_LAYER",
            rejection_message=(
                "PDF 未检测到可提取文本层（可能是扫描件或图片型 PDF）。"
                "请上传文字版 PDF，或用 Word 另存为 .docx 后重试。"
            ),
        )
    return PdfProbe(
        pages=pages,
        encrypted=False,
        median_chars_per_page=median_chars,
        image_area_ratio=median_image_ratio,
        sampled_pages=len(samples),
    )


def _sample_pages(page_count: int) -> list[int]:
    if page_count <= MAX_SAMPLED_PAGES:
        return list(range(page_count))
    step = max(1, page_count // MAX_SAMPLED_PAGES)
    indexes = list(range(0, page_count, step))[:MAX_SAMPLED_PAGES]
    if page_count - 1 not in indexes:
        indexes[-1] = page_count - 1
    return sorted(set(indexes))


def _image_area_ratio(page: fitz.Page) -> float:
    page_area = abs(page.rect)
    if page_area <= 0:
        return 0.0
    covered = 0.0
    try:
        images = page.get_image_info()
    except Exception:  # noqa: BLE001 - 个别 PDF 图像信息读取失败不影响文本判断
        return 0.0
    for image in images:
        bbox = image.get("bbox")
        if not bbox:
            continue
        rect = fitz.Rect(bbox) & page.rect
        if not rect.is_empty:
            covered += abs(rect)
    return min(covered / page_area, 1.0)


def _reject(
    code: str,
    message: str,
    *,
    pages: int,
    encrypted: bool = False,
) -> PdfProbe:
    return PdfProbe(
        pages=pages,
        encrypted=encrypted,
        median_chars_per_page=0,
        image_area_ratio=0.0,
        sampled_pages=0,
        rejection_code=code,
        rejection_message=message,
    )
