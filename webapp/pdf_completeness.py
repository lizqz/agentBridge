"""PDF 转换后的内容完整性校验。

独立性约束：本模块只读取 PDF（PyMuPDF）与转换后的 DOCX（python-docx），
不依赖 core/docparse.py、core/reading_flow.py 或 ir_pipeline/document.py，
避免 PDF 校验逻辑污染现有 docx 解析链路。

校验维度：
- 文本：全局 3-gram 覆盖率、逐页覆盖率、整行缺失、字符集合差异；
- 表格：逻辑表召回/精度、单元格命中、行列数、图片化表格；
- XML 示例：根元素、元素集 F1、无法识别样例的原始文本命中。
"""

from __future__ import annotations

import html
import json
import logging
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)

TEXT_GLOBAL_MIN = 0.98
PAGE_COVERAGE_MIN = 0.90
PAGE_COVERAGE_HARD_FLOOR = 0.80
PAGE_EXEMPT_CHARS = 50
MISSING_LINE_MIN_CHARS = 20
MISSING_LINE_HIT_MIN = 0.70
CHAR_DIFF_MAX = 0.005
TABLE_RECALL_MIN = 0.95
TABLE_PRECISION_MIN = 0.90
TABLE_CELL_HIT_MIN = 0.95
TABLE_MIN_AREA_RATIO = 0.005
TABLE_MIN_TEXT_CHARS = 20
IMAGE_BLOCK_MIN_AREA_RATIO = 0.02
XML_RECALL_MIN = 1.0
XML_ELEMENT_F1_MIN = 0.95

_WHITESPACE_RE = re.compile(r"\s+")
_PAGE_NUMBER_RE = re.compile(r"^\s*[-–—]?\s*\d+\s*[-–—]?\s*$")
_XML_START_RE = re.compile(r"^<\s*([A-Za-z_][\w:.-]*)")
_TAG_RE = re.compile(r"<\s*(/?)\s*([A-Za-z_][\w:.-]*)")
_HTML_ROOT_BLACKLIST = {"pre", "code", "span", "div", "p", "br", "table", "tr", "td"}


def _format_percent(value: float) -> str:
    """统一按一位小数展示百分比；阈值比较仍使用原始值。"""
    return f"{value * 100:.1f}%"


@dataclass
class _PdfLine:
    text: str
    y0: float
    y1: float


@dataclass
class _PdfPage:
    number: int
    width: float
    height: float
    lines: list[_PdfLine] = field(default_factory=list)

    @property
    def text(self) -> str:
        return _normalize_match("".join(line.text for line in self.lines))


@dataclass
class _PdfTable:
    page: int
    page_height: float
    bbox: tuple[float, float, float, float]
    rows: list[list[str]]
    text_chars: int
    pages: list[int] = field(default_factory=list)
    columns: tuple[float, ...] = ()

    @property
    def last_page(self) -> int:
        return self.pages[-1] if self.pages else self.page

    @property
    def col_count(self) -> int:
        return max((len(row) for row in self.rows), default=0)

    @property
    def header_signature(self) -> str:
        if not self.rows:
            return ""
        return _normalize_match("".join(self.rows[0]))


@dataclass
class _XmlCandidate:
    root: str
    elements: list[str]
    raw: str
    page: int | None
    low_confidence: bool = False
    reason: str = ""


@dataclass
class CompletenessReport:
    verdict: str
    metrics: dict[str, Any]
    pages: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    table_detail: dict[str, Any]
    xml_detail: dict[str, Any]
    document: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "generatedAt": datetime.now(UTC).isoformat(),
            "verdict": self.verdict,
            "metrics": self.metrics,
            "pages": self.pages,
            "issues": self.issues,
            "tables": self.table_detail,
            "xmlSamples": self.xml_detail,
            "document": self.document,
        }

    def primary_error_code(self) -> str:
        for issue in self.issues:
            if issue.get("severity") == "fail":
                return str(issue.get("code") or "PDF_CONTENT_INCOMPLETE")
        return "PDF_CONTENT_INCOMPLETE"

    def summary_message(self) -> str:
        failures = [
            str(issue.get("detail") or "")
            for issue in self.issues
            if issue.get("severity") == "fail"
        ]
        if not failures:
            failures = [
                str(issue.get("detail") or "")
                for issue in self.issues
                if issue.get("severity") == "warn"
            ][:2]
        prefix = "PDF 内容完整性校验未通过" if self.verdict == "fail" else "PDF 转换存在轻微缺失"
        body = "；".join(item for item in failures[:4] if item) or "未达标"
        return f"{prefix}：{body}。请用 Word 将 PDF 另存为 .docx 后重试。"


def verify_pdf_against_docx(
    pdf_path: str | Path,
    docx_path: str | Path,
    *,
    output_path: str | Path | None = None,
) -> CompletenessReport:
    pdf_file = Path(pdf_path)
    docx_file = Path(docx_path)
    pages = _read_pdf_pages(pdf_file)
    _strip_marginal_noise(pages)
    pdf_text = "".join(page.text for page in pages)
    docx_text, docx_tables, docx_blocks = _read_docx(docx_file)

    # 文本覆盖率按“行内 3-gram”计算：docx 会重排版，跨行/跨段边界的
    # 3-gram 不能作为内容缺失证据，否则会把换行差异误报成丢失内容。
    pdf_grams = _line_grams([line.text for page in pages for line in page.lines])
    docx_grams = _line_grams(docx_blocks)
    text_coverage = _containment(pdf_grams, docx_grams)

    page_rows: list[dict[str, Any]] = []
    for page in pages:
        normalized = page.text
        chars = len(normalized)
        if chars < PAGE_EXEMPT_CHARS:
            coverage = 1.0
            exempt = True
        else:
            coverage = _containment(
                _line_grams([line.text for line in page.lines]), docx_grams
            )
            exempt = False
        page_rows.append(
            {
                "page": page.number,
                "chars": chars,
                "coverage": round(coverage, 4),
                "exempt": exempt,
            }
        )
    effective_pages = [row for row in page_rows if not row["exempt"]]
    min_page_coverage = (
        min(row["coverage"] for row in effective_pages) if effective_pages else 1.0
    )

    missing_lines = _missing_lines(pages, docx_blocks)
    missing_run_chars = sum(item["chars"] for item in missing_lines)
    char_diff = _character_diff(pdf_text, docx_text)

    pdf_tables, image_tables = _read_pdf_tables(pdf_file)
    table_metrics, table_issues = _evaluate_tables(pdf_tables, docx_tables)

    pdf_xml, pdf_xml_bad = _collect_xml_from_pages(pages)
    docx_xml = _collect_xml_from_texts(docx_blocks)
    xml_metrics, xml_issues = _evaluate_xml(
        pdf_xml, pdf_xml_bad, docx_xml, docx_text
    )

    issues: list[dict[str, Any]] = []

    def add(severity: str, code: str, detail: str, page: int | None = None) -> None:
        item: dict[str, Any] = {"severity": severity, "code": code, "detail": detail}
        if page is not None:
            item["page"] = page
        issues.append(item)

    if text_coverage < TEXT_GLOBAL_MIN:
        add(
            "fail",
            "PDF_TEXT_INCOMPLETE",
            f"文本覆盖率 {_format_percent(text_coverage)}（阈值 {_format_percent(TEXT_GLOBAL_MIN)}）",
        )
    worst_page = min(effective_pages, key=lambda row: row["coverage"], default=None)
    if worst_page is not None and worst_page["coverage"] < PAGE_COVERAGE_HARD_FLOOR:
        add(
            "fail",
            "PDF_PAGE_TEXT_MISSING",
            f"第 {worst_page['page']} 页文本覆盖率 {_format_percent(worst_page['coverage'])}"
            f"（硬底线 {_format_percent(PAGE_COVERAGE_HARD_FLOOR)}）",
            page=worst_page["page"],
        )
    elif worst_page is not None and worst_page["coverage"] < PAGE_COVERAGE_MIN:
        add(
            "warn",
            "PDF_PAGE_TEXT_PARTIAL",
            f"第 {worst_page['page']} 页文本覆盖率 {_format_percent(worst_page['coverage'])}"
            f"（建议 {_format_percent(PAGE_COVERAGE_MIN)}）",
            page=worst_page["page"],
        )
    if missing_run_chars >= MISSING_LINE_MIN_CHARS:
        first = missing_lines[0]
        add(
            "fail",
            "PDF_TEXT_RUN_MISSING",
            f"共 {len(missing_lines)} 处片段、{missing_run_chars} 个字符未出现在 docx 中，"
            f"起始第 {first['page']} 页",
            page=first["page"],
        )
    if char_diff["ratio"] > CHAR_DIFF_MAX:
        add(
            "fail",
            "PDF_CHAR_MISMATCH",
            f"字符集合差异 {_format_percent(char_diff['ratio'])}"
            f"（阈值 {_format_percent(CHAR_DIFF_MAX)}）",
        )
    issues.extend(table_issues)
    issues.extend(xml_issues)
    for image_table in image_tables:
        add(
            "warn",
            "PDF_IMAGE_TABLE",
            f"第 {image_table['page']} 页检测到图片化表格，未参与自动校验，请人工确认",
            page=image_table["page"],
        )

    severity_order = {"fail": 0, "warn": 1}
    issues.sort(key=lambda item: (severity_order.get(item["severity"], 2), item.get("page") or 0))
    verdict = "fail" if any(item["severity"] == "fail" for item in issues) else (
        "warn" if any(item["severity"] == "warn" for item in issues) else "pass"
    )

    report = CompletenessReport(
        verdict=verdict,
        metrics={
            "textCoverageGlobal": round(text_coverage, 4),
            "textCoverageMinPage": round(min_page_coverage, 4),
            "missingRunChars": missing_run_chars,
            "missingLineCount": len(missing_lines),
            "charDiffRatio": round(char_diff["ratio"], 6),
            "tableRecall": round(table_metrics["recall"], 4),
            "tablePrecision": round(table_metrics["precision"], 4),
            "cellHitRate": round(table_metrics["cellHitRate"], 4),
            "xmlRecall": round(xml_metrics["recall"], 4),
            "xmlElementF1": round(xml_metrics["f1"], 4),
        },
        pages=page_rows,
        issues=issues,
        table_detail={
            **table_metrics,
            "pdfCount": len(pdf_tables),
            "docxCount": len(docx_tables),
            "imageTables": image_tables,
        },
        xml_detail={
            **xml_metrics,
            "pdfCount": len(pdf_xml),
            "docxCount": len(docx_xml),
            "lowConfidence": [
                {"page": item.page, "reason": item.reason, "raw": item.raw[:200]}
                for item in pdf_xml_bad
            ],
        },
        document={
            "sourceName": pdf_file.name,
            "sourceBytes": pdf_file.stat().st_size,
            "docxName": docx_file.name,
            "docxBytes": docx_file.stat().st_size,
            "pdfPages": len(pages),
        },
    )
    if output_path is not None:
        _write_report(Path(output_path), report)
    return report


# ---------------------------------------------------------------------------
# PDF / DOCX 读取
# ---------------------------------------------------------------------------


def _read_pdf_pages(pdf_path: Path) -> list[_PdfPage]:
    import fitz

    pages: list[_PdfPage] = []
    with fitz.open(pdf_path) as document:
        for index, page in enumerate(document):
            raw = page.get_text("dict")
            lines: list[_PdfLine] = []
            for block in raw.get("blocks", []):
                for line in block.get("lines", []):
                    text = "".join(span.get("text", "") for span in line.get("spans", []))
                    if not text.strip():
                        continue
                    bbox = line.get("bbox") or (0.0, 0.0, 0.0, 0.0)
                    lines.append(
                        _PdfLine(
                            text=text,
                            y0=float(bbox[1]),
                            y1=float(bbox[3]),
                        )
                    )
            pages.append(
                _PdfPage(
                    number=index + 1,
                    width=float(page.rect.width),
                    height=float(page.rect.height),
                    lines=lines,
                )
            )
    return pages


def _read_docx(path: Path) -> tuple[str, list[list[list[str]]], list[str]]:
    from docx import Document

    document = Document(str(path))
    blocks: list[str] = []
    tables: list[list[list[str]]] = []
    gaps: list[list[str]] = []
    pending: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = _docx_paragraph_text(child, document)
            if text:
                blocks.append(text)
                pending.append(text)
        elif tag == "tbl":
            rows = _docx_table_rows(child, document)
            if rows:
                tables.append(rows)
                gaps.append(pending)
                pending = []
                blocks.extend(value for row in rows for value in row if value)
    text = _normalize_match(" ".join(blocks))
    return text, _merge_docx_continuations(tables, gaps, blocks), blocks


def _docx_paragraph_text(element: Any, document: Any) -> str:
    from docx.text.paragraph import Paragraph

    return Paragraph(element, document).text.strip()


def _docx_table_rows(element: Any, document: Any) -> list[list[str]]:
    from docx.table import Table

    rows: list[list[str]] = []
    for row in Table(element, document).rows:
        values = [_clean_cell(cell.text) for cell in row.cells]
        if any(values):
            rows.append(values)
    return rows


def _merge_docx_continuations(
    tables: Sequence[list[list[str]]],
    gaps: Sequence[Sequence[str]],
    all_paragraphs: Sequence[str],
) -> list[list[list[str]]]:
    """把 docx 中同表头、同列且中间只隔页眉页脚的相邻表合并成一张逻辑表。

    pdf2docx 不会跨页合并表格：PDF 一张跨页表会变成 docx 的两张表（第二张
    重复表头），中间只夹着页眉页脚文本。若不合并，行数/单元格命中会把
    “分表”误判成“丢行”。中间夹着正文段落的同表头表格不合并，避免把两张
    真正的表揉成一张。
    """
    paragraph_counts = Counter(all_paragraphs)
    repeated = {text for text, count in paragraph_counts.items() if count >= 2}

    merged: list[list[list[str]]] = []
    for index, rows in enumerate(tables):
        if merged and rows and index < len(gaps):
            previous = merged[-1]
            same_header = _text_similarity(
                _normalize_match("".join(previous[0])),
                _normalize_match("".join(rows[0])),
            ) >= 0.8
            only_marginal = all(
                _PAGE_NUMBER_RE.match(text) or text in repeated
                for text in gaps[index]
            )
            if same_header and only_marginal and _col_count(previous) == _col_count(rows):
                previous.extend(rows[1:])
                continue
        merged.append([list(row) for row in rows])
    return merged


def _strip_marginal_noise(pages: list[_PdfPage]) -> None:
    if not pages:
        return
    counts: Counter[str] = Counter()
    for page in pages:
        seen: set[str] = set()
        for line in page.lines:
            if not _in_margin(page, line):
                continue
            key = _normalize_match(line.text)
            if len(key) >= 2 and key not in seen:
                counts[key] += 1
                seen.add(key)
    threshold = max(2, math.ceil(len(pages) * 0.5))
    repeated = {key for key, count in counts.items() if count >= threshold}
    for page in pages:
        kept: list[_PdfLine] = []
        for line in page.lines:
            if _in_margin(page, line):
                if _PAGE_NUMBER_RE.match(line.text):
                    continue
                if _normalize_match(line.text) in repeated:
                    continue
            kept.append(line)
        page.lines = kept


def _in_margin(page: _PdfPage, line: _PdfLine) -> bool:
    return line.y1 <= page.height * 0.08 or line.y0 >= page.height * 0.92


# ---------------------------------------------------------------------------
# 文本指标
# ---------------------------------------------------------------------------


def _normalize_match(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("\u3000", " ")
    return _WHITESPACE_RE.sub("", text)


def _clean_cell(text: str | None) -> str:
    return _WHITESPACE_RE.sub(" ", (text or "").replace("\n", " ")).strip()


def _grams(text: str, size: int = 3) -> set[str]:
    if not text:
        return set()
    if len(text) <= size:
        return {text}
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def _line_grams(lines: Sequence[str], size: int = 3) -> set[str]:
    """逐行取 n-gram 后取并集，消除换行/重排版引入的跨行 n-gram。"""
    grams: set[str] = set()
    for line in lines:
        normalized = _normalize_match(line)
        if normalized:
            grams |= _grams(normalized, size)
    return grams


def _containment(part: set[str], whole: set[str]) -> float:
    if not part:
        return 1.0
    if not whole:
        return 0.0
    return len(part & whole) / len(part)


def _missing_lines(pages: Sequence[_PdfPage], docx_lines: Sequence[str]) -> list[dict[str, Any]]:
    docx_grams = _line_grams(docx_lines, 20)
    missing: list[dict[str, Any]] = []
    for page in pages:
        for line in page.lines:
            normalized = _normalize_match(line.text)
            if _content_chars(normalized) < 12 or len(normalized) < MISSING_LINE_MIN_CHARS:
                continue
            hit = _containment(_grams(normalized, 20), docx_grams)
            if hit < MISSING_LINE_HIT_MIN:
                missing.append(
                    {
                        "page": page.number,
                        "chars": len(normalized),
                        "text": line.text.strip()[:80],
                        "hit": round(hit, 4),
                    }
                )
    return missing


def _character_diff(pdf_text: str, docx_text: str) -> dict[str, Any]:
    total = len(pdf_text)
    if total == 0:
        return {"ratio": 0.0, "top": []}
    docx_chars = set(docx_text)
    missing = Counter(char for char in pdf_text if char not in docx_chars)
    ratio = sum(missing.values()) / total
    return {
        "ratio": ratio,
        "top": [
            {"char": char, "count": count}
            for char, count in missing.most_common(10)
        ],
    }


def _content_chars(text: str) -> int:
    return sum(1 for char in text if char.isalnum() or "\u4e00" <= char <= "\u9fff")


# ---------------------------------------------------------------------------
# 表格指标
# ---------------------------------------------------------------------------


def _read_pdf_tables(pdf_path: Path) -> tuple[list[_PdfTable], list[dict[str, Any]]]:
    import fitz

    tables: list[_PdfTable] = []
    image_tables: list[dict[str, Any]] = []
    content_top: dict[int, float] = {}
    with fitz.open(pdf_path) as document:
        for index, page in enumerate(document):
            page_area = abs(page.rect)
            if page_area <= 0:
                continue
            image_tables.extend(_collect_image_blocks(page, index + 1, page_area))
            content_top[index + 1] = _page_content_top(page)
            try:
                finder = page.find_tables()
            except Exception as error:  # noqa: BLE001 - 单页检测失败不阻断整体校验
                LOGGER.warning("PDF 表格检测失败 page=%d error=%s", index + 1, error)
                continue
            for table in finder.tables:
                rows = _table_rows(table)
                if not rows:
                    continue
                bbox = tuple(float(value) for value in table.bbox)
                table_area = max(
                    (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]),
                    0.0,
                )
                area_ratio = table_area / page_area
                text_chars = sum(len(cell) for row in rows for cell in row)
                col_count = max((len(row) for row in rows), default=0)
                if (
                    len(rows) < 2
                    or col_count < 2
                    or text_chars < TABLE_MIN_TEXT_CHARS
                    or area_ratio < TABLE_MIN_AREA_RATIO
                ):
                    continue
                tables.append(
                    _PdfTable(
                        page=index + 1,
                        page_height=float(page.rect.height),
                        bbox=bbox,
                        rows=rows,
                        text_chars=text_chars,
                        pages=[index + 1],
                        columns=_column_bounds(table),
                    )
                )
    return _merge_cross_page_tables(tables, content_top), image_tables


def _page_content_top(page: Any) -> float:
    """页面正文第一行的 y 坐标（忽略页眉），用来判断表格是否“页首第一块内容”。"""
    height = float(page.rect.height)
    top = height
    try:
        blocks = page.get_text("blocks") or []
    except Exception:  # noqa: BLE001
        return top
    for block in blocks:
        if len(block) < 5:
            continue
        text = str(block[4] or "").strip()
        if not text:
            continue
        if float(block[1]) <= height * 0.08 or float(block[3]) >= height * 0.92:
            continue
        top = min(top, float(block[1]))
    return top


def _column_bounds(table: Any) -> tuple[float, ...]:
    """取首行单元格的 x 边界，用于判断跨页表是否同一套列宽。"""
    try:
        cells = list(table.rows[0].cells)
    except Exception:  # noqa: BLE001 - 取不到单元格边界不影响其它校验
        return ()
    if not cells:
        return ()
    bounds = [float(cell[0]) for cell in cells]
    bounds.append(float(cells[-1][2]))
    return tuple(bounds)


def _collect_image_blocks(
    page: Any,
    page_number: int,
    page_area: float,
) -> list[dict[str, Any]]:
    """报告页面上的大块图片区域（扫描件表格/截图），不静默跳过。

    ``find_tables`` 依赖矢量线与文本锚点，纯图片化的表格根本不会被识别成
    表格；这里退一步按“面积占比 + 区域内几乎没有文本层”识别图片内容块。
    """
    import fitz

    try:
        images = page.get_image_info()
    except Exception:  # noqa: BLE001 - 图片信息读取失败不影响文本校验
        return []
    reported: list[fitz.Rect] = []
    blocks: list[dict[str, Any]] = []
    for image in images:
        bbox = image.get("bbox")
        if not bbox:
            continue
        rect = fitz.Rect(bbox) & page.rect
        if rect.is_empty:
            continue
        ratio = abs(rect) / page_area
        if ratio < IMAGE_BLOCK_MIN_AREA_RATIO:
            continue
        if any(rect in existing for existing in reported):
            continue
        try:
            text = page.get_text("text", clip=rect) or ""
        except Exception:  # noqa: BLE001
            text = ""
        text_chars = len(_normalize_match(text))
        if text_chars >= TABLE_MIN_TEXT_CHARS:
            continue
        reported.append(rect)
        blocks.append(
            {
                "page": page_number,
                "bbox": [round(value, 1) for value in tuple(rect)],
                "imageRatio": round(min(ratio, 1.0), 3),
                "textChars": text_chars,
            }
        )
    return blocks


def _table_rows(table: Any) -> list[list[str]]:
    try:
        extracted = table.extract()
    except Exception:  # noqa: BLE001
        return []
    rows = [
        [_clean_cell(cell) for cell in row]
        for row in (extracted or [])
    ]
    while rows and not any(rows[0]):
        rows.pop(0)
    while rows and not any(rows[-1]):
        rows.pop()
    return [row for row in rows if any(row)]


def _merge_cross_page_tables(
    tables: list[_PdfTable],
    content_top: dict[int, float] | None = None,
) -> list[_PdfTable]:
    merged: list[_PdfTable] = []
    for table in tables:
        if merged:
            previous = merged[-1]
            same_header = (
                previous.header_signature
                and table.header_signature
                and _text_similarity(previous.header_signature, table.header_signature) >= 0.8
            )
            continues = (
                table.page == previous.last_page + 1
                and previous.bbox[3] >= previous.page_height * 0.70
                and table.bbox[1] <= table.page_height * 0.30
                and _is_first_content(table, content_top)
            )
            if continues and previous.col_count == table.col_count:
                if same_header:
                    previous.rows.extend(table.rows[1:])
                    previous.pages.append(table.page)
                    previous.bbox = (
                        previous.bbox[0],
                        previous.bbox[1],
                        table.bbox[2],
                        table.bbox[3],
                    )
                    continue
                if len(previous.rows) == 1 and _columns_aligned(previous, table):
                    # 表头单独留在上一页页底、表体整块在下一页页首且未重复表头：
                    # 这是同一张表被 page break 切开，不是两张表。
                    previous.rows.extend(table.rows)
                    previous.pages.append(table.page)
                    previous.bbox = (
                        previous.bbox[0],
                        previous.bbox[1],
                        table.bbox[2],
                        table.bbox[3],
                    )
                    continue
        merged.append(table)
    return merged


def _columns_aligned(left: _PdfTable, right: _PdfTable, tolerance: float = 3.0) -> bool:
    if not left.columns or not right.columns:
        return False
    if len(left.columns) != len(right.columns):
        return False
    return all(
        abs(a - b) <= tolerance
        for a, b in zip(left.columns, right.columns, strict=False)
    )


def _is_first_content(table: _PdfTable, content_top: dict[int, float] | None) -> bool:
    """表格上方没有正文，才算“页首第一块内容”。

    两张表恰好同表头（例如每节都以“参数名/中文名/必填/数据类型/说明”开头）
    时，仅凭表头相似会把上一页页底的 A 表和下一页页中的 B 表误并成一张。
    """
    if not content_top:
        return True
    top = content_top.get(table.page)
    if top is None:
        return True
    return table.bbox[1] <= top + 2.0


def _evaluate_tables(
    pdf_tables: Sequence[_PdfTable],
    docx_tables: Sequence[list[list[str]]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    pairs = _match_tables(pdf_tables, docx_tables)
    matched_pdf = {index for index, _ in pairs}
    matched_docx = {index for _, index in pairs}
    recall = len(matched_pdf) / len(pdf_tables) if pdf_tables else 1.0
    precision = len(matched_docx) / len(docx_tables) if docx_tables else (
        1.0 if not pdf_tables else 0.0
    )
    hit_values: list[float] = []
    for pdf_index, docx_index in pairs:
        pdf_table = pdf_tables[pdf_index]
        docx_rows = docx_tables[docx_index]
        pdf_grams = _grams(_rows_text(pdf_table.rows))
        docx_grams = _grams(_rows_text(docx_rows))
        hit = _containment(pdf_grams, docx_grams)
        hit_values.append(hit)
        pdf_body = max(len(pdf_table.rows) - 1, 0)
        docx_body = max(len(docx_rows) - 1, 0)
        if docx_body < pdf_body - 1:
            issues.append(
                {
                    "severity": "fail",
                    "code": "PDF_TABLE_ROW_MISSING",
                    "page": pdf_table.page,
                    "detail": (
                        f"第 {pdf_table.page} 页表格行数 {docx_body}"
                        f" 少于 PDF 的 {pdf_body}"
                    ),
                }
            )
        pdf_cols = pdf_table.col_count
        docx_cols = max((len(row) for row in docx_rows), default=0)
        if docx_cols < pdf_cols - 1:
            issues.append(
                {
                    "severity": "fail",
                    "code": "PDF_TABLE_COLUMN_MISSING",
                    "page": pdf_table.page,
                    "detail": (
                        f"第 {pdf_table.page} 页表格列数 {docx_cols}"
                        f" 少于 PDF 的 {pdf_cols}"
                    ),
                }
            )
        elif abs(docx_cols - pdf_cols) == 1:
            issues.append(
                {
                    "severity": "warn",
                    "code": "PDF_TABLE_COLUMN_PARTIAL",
                    "page": pdf_table.page,
                    "detail": (
                        f"第 {pdf_table.page} 页表格列数 {docx_cols}"
                        f" 与 PDF 的 {pdf_cols} 相差 1，请核对合并单元格"
                    ),
                }
            )
    cell_hit = sum(hit_values) / len(hit_values) if hit_values else 1.0

    if pdf_tables and recall < TABLE_RECALL_MIN:
        unmatched = [pdf_tables[index] for index in range(len(pdf_tables)) if index not in matched_pdf]
        detail = "、".join(
            f"第 {table.page} 页表格" for table in unmatched[:4]
        )
        issues.append(
            {
                "severity": "fail",
                "code": "PDF_TABLE_MISSING",
                "page": unmatched[0].page if unmatched else None,
                "detail": (
                    f"表格召回 {_format_percent(recall)}（阈值 {_format_percent(TABLE_RECALL_MIN)}），"
                    f"缺失：{detail or '未知'}"
                ),
            }
        )
    if pdf_tables and precision < TABLE_PRECISION_MIN:
        issues.append(
            {
                "severity": "warn",
                "code": "PDF_TABLE_EXTRA",
                "detail": f"docx 表格精度 {_format_percent(precision)}，存在 PDF 侧未匹配的表",
            }
        )
    if pdf_tables and cell_hit < TABLE_CELL_HIT_MIN:
        issues.append(
            {
                "severity": "fail",
                "code": "PDF_TABLE_CELL_MISSING",
                "detail": (
                    f"表格单元格命中率 {_format_percent(cell_hit)}"
                    f"（阈值 {_format_percent(TABLE_CELL_HIT_MIN)}）"
                ),
            }
        )
    return (
        {
            "recall": recall,
            "precision": precision,
            "cellHitRate": cell_hit,
            "matchedCount": len(pairs),
            "unmatchedPdf": [
                {
                    "page": table.page,
                    "rows": len(table.rows),
                    "cols": table.col_count,
                    "header": table.header_signature[:60],
                }
                for index, table in enumerate(pdf_tables)
                if index not in matched_pdf
            ],
            "unmatchedDocx": [
                {"rows": len(docx_tables[index]), "cols": _col_count(docx_tables[index])}
                for index in range(len(docx_tables))
                if index not in matched_docx
            ],
        },
        issues,
    )


def _match_tables(
    pdf_tables: Sequence[_PdfTable],
    docx_tables: Sequence[list[list[str]]],
) -> list[tuple[int, int]]:
    candidates: list[tuple[float, int, int]] = []
    for pdf_index, pdf_table in enumerate(pdf_tables):
        for docx_index, docx_rows in enumerate(docx_tables):
            score = _table_score(pdf_table.rows, docx_rows)
            if score >= 0.35:
                candidates.append((score, pdf_index, docx_index))
    candidates.sort(reverse=True)
    used_pdf: set[int] = set()
    used_docx: set[int] = set()
    pairs: list[tuple[int, int]] = []
    for _, pdf_index, docx_index in candidates:
        if pdf_index in used_pdf or docx_index in used_docx:
            continue
        used_pdf.add(pdf_index)
        used_docx.add(docx_index)
        pairs.append((pdf_index, docx_index))
    return pairs


def _table_score(pdf_rows: Sequence[Sequence[str]], docx_rows: Sequence[Sequence[str]]) -> float:
    pdf_text = _rows_text(pdf_rows)
    docx_text = _rows_text(docx_rows)
    pdf_grams = _grams(pdf_text)
    docx_grams = _grams(docx_text)
    if not pdf_grams or not docx_grams:
        return 0.0
    jaccard = len(pdf_grams & docx_grams) / len(pdf_grams | docx_grams)
    pdf_header = _normalize_match("".join(pdf_rows[0])) if pdf_rows else ""
    docx_header = _normalize_match("".join(docx_rows[0])) if docx_rows else ""
    header_similarity = _text_similarity(pdf_header, docx_header)
    return 0.7 * jaccard + 0.3 * header_similarity


def _rows_text(rows: Sequence[Sequence[str]]) -> str:
    return _normalize_match("".join("".join(row) for row in rows))


def _col_count(rows: Sequence[Sequence[str]]) -> int:
    return max((len(row) for row in rows), default=0)


def _text_similarity(left: str, right: str) -> float:
    left_grams = _grams(left)
    right_grams = _grams(right)
    if not left_grams or not right_grams:
        return 0.0
    return len(left_grams & right_grams) / max(len(left_grams), len(right_grams))


# ---------------------------------------------------------------------------
# XML 示例
# ---------------------------------------------------------------------------


def _collect_xml_from_pages(
    pages: Sequence[_PdfPage],
) -> tuple[list[_XmlCandidate], list[_XmlCandidate]]:
    candidates: list[_XmlCandidate] = []
    bad: list[_XmlCandidate] = []
    for page in pages:
        lines = [line.text.strip() for line in page.lines]
        _collect_xml_from_lines(lines, page.number, candidates, bad)
    return _dedupe_xml(candidates), bad


def _collect_xml_from_texts(blocks: Sequence[str]) -> list[_XmlCandidate]:
    lines = [line.strip() for block in blocks for line in block.splitlines() if line.strip()]
    candidates: list[_XmlCandidate] = []
    bad: list[_XmlCandidate] = []
    _collect_xml_from_lines(lines, None, candidates, bad)
    return _dedupe_xml(candidates)


def _collect_xml_from_lines(
    lines: Sequence[str],
    page: int | None,
    candidates: list[_XmlCandidate],
    bad: list[_XmlCandidate],
) -> None:
    index = 0
    while index < len(lines):
        line = lines[index]
        if not _XML_START_RE.match(line):
            index += 1
            continue
        block = [line]
        index += 1
        while index < len(lines):
            next_line = lines[index]
            if not next_line:
                break
            if _XML_START_RE.match(next_line) or next_line.startswith("</"):
                block.append(next_line)
                index += 1
                continue
            if not block[-1].rstrip().endswith(">"):
                block.append(next_line)
                index += 1
                continue
            break
        raw = _join_xml_lines(block)
        candidate = _parse_xml_candidate(raw, page)
        if candidate is None:
            bad.append(
                _XmlCandidate(
                    root="",
                    elements=[],
                    raw=raw,
                    page=page,
                    low_confidence=True,
                    reason="无法解析为 XML",
                )
            )
        elif candidate.low_confidence:
            bad.append(candidate)
        else:
            candidates.append(candidate)
        index += 1


def _join_xml_lines(lines: Sequence[str]) -> str:
    if not lines:
        return ""
    parts = [lines[0].strip()]
    for line in lines[1:]:
        previous = parts[-1]
        if previous.endswith(">"):
            parts.append("\n" + line.strip())
        else:
            parts.append(line.strip())
    return "".join(parts)


def _parse_xml_candidate(raw: str, page: int | None) -> _XmlCandidate | None:
    normalized = raw.strip()
    if len(normalized) < 20:
        return None
    cleaned = _strip_html_wrapper(normalized)
    if "&lt;" in cleaned and "<" not in cleaned.replace("&lt;", ""):
        cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"<\s*br\s*/?\s*>", "\n", cleaned, flags=re.IGNORECASE)
    try:
        root = _parse_xml_root(cleaned)
        elements = _xml_elements(cleaned)
    except ValueError as error:
        return _XmlCandidate(
            root="",
            elements=[],
            raw=cleaned,
            page=page,
            low_confidence=True,
            reason=str(error),
        )
    if root.lower() in _HTML_ROOT_BLACKLIST:
        return _XmlCandidate(
            root=root,
            elements=elements,
            raw=cleaned,
            page=page,
            low_confidence=True,
            reason=f"根元素 {root} 是 HTML 包装",
        )
    if not elements:
        return _XmlCandidate(
            root=root,
            elements=[],
            raw=cleaned,
            page=page,
            low_confidence=True,
            reason="未识别到子元素",
        )
    return _XmlCandidate(root=root, elements=elements, raw=cleaned, page=page)


def _strip_html_wrapper(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"^<\s*(pre|code)[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</\s*(pre|code)\s*>$", "", text, flags=re.IGNORECASE)
    return text.strip()


def _parse_xml_root(raw: str) -> str:
    try:
        import xml.etree.ElementTree as ET

        ET.fromstring(raw)
        match = _TAG_RE.search(raw)
        if not match or match.group(1):
            raise ValueError("未找到根元素")
        return match.group(2)
    except ET.ParseError:
        match = _TAG_RE.search(raw)
        if not match or match.group(1):
            raise ValueError("未找到根元素") from None
        root = match.group(2)
        if not re.search(rf"</\s*{re.escape(root)}\s*>", raw):
            raise ValueError("标签不闭合")
        return root


def _xml_elements(raw: str) -> list[str]:
    tags = [
        match.group(2)
        for match in _TAG_RE.finditer(raw)
        if not match.group(1)
    ]
    if not tags:
        return []
    root = tags[0]
    return [tag for tag in tags[1:] if tag != root]


def _dedupe_xml(candidates: Sequence[_XmlCandidate]) -> list[_XmlCandidate]:
    result: list[_XmlCandidate] = []
    for candidate in candidates:
        duplicate = False
        for existing in result:
            if existing.root == candidate.root:
                similarity = _element_f1(existing.elements, candidate.elements)
                if similarity >= 0.9:
                    duplicate = True
                    if len(candidate.raw) > len(existing.raw):
                        existing.raw = candidate.raw
                        existing.elements = candidate.elements
                    break
        if not duplicate:
            result.append(candidate)
    return result


def _evaluate_xml(
    pdf_xml: Sequence[_XmlCandidate],
    pdf_bad: Sequence[_XmlCandidate],
    docx_xml: Sequence[_XmlCandidate],
    docx_text: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    matched: list[float] = []
    unmatched: list[_XmlCandidate] = []
    for candidate in pdf_xml:
        best = 0.0
        best_root = ""
        for docx_candidate in docx_xml:
            score = _element_f1(candidate.elements, docx_candidate.elements)
            if docx_candidate.root == candidate.root:
                score = max(score, 0.0)
            else:
                score = min(score, 0.5)
            if score > best:
                best = score
                best_root = docx_candidate.root
        if best >= 0.8:
            matched.append(best)
        else:
            unmatched.append(candidate)
            if best_root and best_root != candidate.root:
                issues.append(
                    {
                        "severity": "fail",
                        "code": "PDF_XML_ROOT_MISMATCH",
                        "page": candidate.page,
                        "detail": (
                            f"第 {candidate.page} 页 XML 根元素 {candidate.root}"
                            f" 与 docx 的 {best_root} 不一致"
                        ),
                    }
                )
    recall = len(matched) / len(pdf_xml) if pdf_xml else 1.0
    f1 = sum(matched) / len(matched) if matched else (1.0 if not pdf_xml else 0.0)

    if pdf_xml and recall < XML_RECALL_MIN:
        first = unmatched[0] if unmatched else pdf_xml[0]
        issues.append(
            {
                "severity": "fail",
                "code": "PDF_XML_SAMPLE_MISSING",
                "page": first.page,
                "detail": (
                    f"XML 示例召回 {_format_percent(recall)}"
                    f"（阈值 {_format_percent(XML_RECALL_MIN)}），"
                    f"缺失根元素：{first.root}"
                ),
            }
        )
    if pdf_xml and f1 < XML_ELEMENT_F1_MIN:
        issues.append(
            {
                "severity": "fail",
                "code": "PDF_XML_ELEMENT_MISMATCH",
                "detail": (
                    f"XML 元素集 F1 {_format_percent(f1)}"
                    f"（阈值 {_format_percent(XML_ELEMENT_F1_MIN)}）"
                ),
            }
        )
    docx_grams = _grams(docx_text, 10)
    bad_unmatched = 0
    for candidate in pdf_bad:
        raw = _normalize_match(candidate.raw)
        if len(raw) < MISSING_LINE_MIN_CHARS:
            continue
        if _containment(_grams(raw, 10), docx_grams) < 0.8:
            bad_unmatched += 1
    if bad_unmatched:
        issues.append(
            {
                "severity": "fail",
                "code": "PDF_XML_SAMPLE_UNRECOGNIZED",
                "detail": f"有 {bad_unmatched} 个 XML 样式代码块无法识别且 docx 中未找到",
            }
        )
    if not pdf_xml and docx_xml:
        issues.append(
            {
                "severity": "warn",
                "code": "PDF_XML_NOT_IN_TEXT_LAYER",
                "detail": "docx 中存在 XML 示例，但 PDF 文本层未检测到，可能为图片或字体映射问题",
            }
        )
    return (
        {
            "recall": recall,
            "f1": f1,
            "matchedCount": len(matched),
            "unmatched": [
                {
                    "page": candidate.page,
                    "root": candidate.root,
                    "elements": candidate.elements[:20],
                }
                for candidate in unmatched
            ],
        },
        issues,
    )


def _element_f1(left: Sequence[str], right: Sequence[str]) -> float:
    left_counter = Counter(left)
    right_counter = Counter(right)
    if not left_counter and not right_counter:
        return 1.0
    if not left_counter or not right_counter:
        return 0.0
    overlap = sum((left_counter & right_counter).values())
    if overlap == 0:
        return 0.0
    precision = overlap / sum(left_counter.values())
    recall = overlap / sum(right_counter.values())
    return 2 * precision * recall / (precision + recall)


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------


def _write_report(path: Path, report: CompletenessReport) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)
