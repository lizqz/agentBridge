"""PDF -> DOCX 双通道补偿。

第一通道是 pdf2docx 的转换产物；本模块用 PyMuPDF 做独立第二通道提取
（``get_text("dict")`` 的 span/bbox、``find_tables`` 的矩阵与 cell bbox），
把第一通道确定性丢失/错位的内容修回一份新的 docx，主解析链路零改动。

补偿四类可复现的缺陷：
1. 跨页表格表体丢失：表头留在上一页页底、表体整块落到下一页页首；
2. JSON 代码块丢行/整块丢失：pdf2docx 生成了空的 1x1 表；
3. 跨页表格续文行被合并单元格吞掉：表后正文没有进入 docx；
4. pdf2docx 的伪表结构：章节标题被做成 1x2 表、代码块被做成 1x1 表、
   表头与表体被 page break 拆成两张表。

对齐依据是表头（字段名）或章节/示例标题，不按行号硬拼。补入内容都带
channel/confidence/page/bbox；与既有内容冲突（半匹配）的片段不落盘，
进 pending 待确认。补偿异常由调用方回退原始转换产物。

独立性约束：本模块只依赖 PyMuPDF 与 python-docx，不引用
core/docparse.py、core/reading_flow.py 或 ir_pipeline/document.py。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)

CHANNEL = "pymupdf"
REPAIR_SCHEMA_VERSION = 2
REPAIR_MANIFEST_NAME = "repair.json"
REPAIRED_DOCX_NAME = "repaired.docx"

LOST_LINE_MIN_CHARS = 8
LOST_LINE_HIT_MAX = 0.80
ALREADY_PRESENT_HIT = 0.90
CONFLICT_HIT = 0.50
HEADER_SIMILARITY_MIN = 0.80
CODE_BLOCK_MIN_LINES = 3
COLUMN_TOLERANCE = 3.0
MARGIN_RATIO = 0.08
PAGE_BOTTOM_RATIO = 0.70
PAGE_TOP_RATIO = 0.30
MARGINAL_TEXT_MAX_CHARS = 60

_WHITESPACE_RE = re.compile(r"\s+")
_PAGE_NUMBER_RE = re.compile(r"^\s*[-–—]?\s*(第\s*)?\d+(\s*页)?\s*[-–—]?\s*$")
_HEADING_NUMBER_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s*$")
_PARAGRAPH_HEADING_RE = re.compile(r"^\s*\d+(?:\.\d+)*\s*[.、]\s*\S")
_EXAMPLE_RE = re.compile(r"(加密|解密)示例")


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("\u3000", " ")
    return _WHITESPACE_RE.sub("", text)


def _clean(text: str | None) -> str:
    return _WHITESPACE_RE.sub(" ", (text or "").replace("\n", " ")).strip()


def _grams(text: str, size: int = 3) -> set[str]:
    if not text:
        return set()
    if len(text) <= size:
        return {text}
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def _containment(part: set[str], whole: set[str]) -> float:
    if not part:
        return 1.0
    if not whole:
        return 0.0
    return len(part & whole) / len(part)


def _similarity(left: str, right: str) -> float:
    left_grams = _grams(left)
    right_grams = _grams(right)
    if not left_grams or not right_grams:
        return 0.0
    return len(left_grams & right_grams) / max(len(left_grams), len(right_grams))


# ---------------------------------------------------------------------------
# 第二通道证据
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PdfLine:
    page: int
    bbox: tuple[float, float, float, float]
    text: str
    order: int


@dataclass(frozen=True)
class PdfTable:
    page: int
    page_height: float
    bbox: tuple[float, float, float, float]
    rows: tuple[tuple[str, ...], ...]
    columns: tuple[float, ...]
    pages: tuple[int, ...]
    regions: tuple[tuple[int, tuple[float, float, float, float]], ...]

    @property
    def col_count(self) -> int:
        return max((len(row) for row in self.rows), default=0)

    @property
    def header(self) -> str:
        return _normalize("".join(self.rows[0])) if self.rows else ""

    @property
    def last_page(self) -> int:
        return self.pages[-1] if self.pages else self.page

    @property
    def last_region(self) -> tuple[int, tuple[float, float, float, float]]:
        if self.regions:
            return self.regions[-1]
        return self.page, self.bbox


@dataclass(frozen=True)
class PdfCodeBlock:
    page: int
    bbox: tuple[float, float, float, float]
    lines: tuple[str, ...]
    start: int
    end: int

    @property
    def text(self) -> str:
        return _clean(" ".join(self.lines))


@dataclass
class PdfEvidence:
    pages: int
    lines: list[PdfLine]
    tables: list[PdfTable]
    blocks: list[PdfCodeBlock]


def extract_pdf_evidence(pdf_path: str | Path) -> PdfEvidence:
    """PyMuPDF 独立提取文本行、表格与 JSON 代码块。"""
    import fitz

    lines: list[PdfLine] = []
    tables: list[PdfTable] = []
    content_top: dict[int, float] = {}
    with fitz.open(Path(pdf_path)) as document:
        total = int(document.page_count)
        for page_index, page in enumerate(document):
            number = page_index + 1
            height = float(page.rect.height)
            top = height
            raw = page.get_text("dict")
            for block in raw.get("blocks", []):
                for line in block.get("lines", []):
                    text = _clean(
                        "".join(span.get("text", "") for span in line.get("spans", []))
                    )
                    if not text:
                        continue
                    bbox = tuple(float(value) for value in (line.get("bbox") or (0, 0, 0, 0)))
                    if bbox[3] <= height * MARGIN_RATIO or bbox[1] >= height * (1 - MARGIN_RATIO):
                        continue  # 页眉页脚与页码不参与补偿
                    top = min(top, bbox[1])
                    lines.append(PdfLine(number, bbox, text, len(lines)))
            content_top[number] = top
            tables.extend(_page_tables(page, number))
    merged = _merge_cross_page_tables(tables, content_top)
    return PdfEvidence(
        pages=total,
        lines=lines,
        tables=merged,
        blocks=_detect_code_blocks(lines),
    )


def _page_tables(page: Any, number: int) -> list[PdfTable]:
    try:
        finder = page.find_tables()
    except Exception as error:  # noqa: BLE001 - 单页失败不影响其它页
        LOGGER.warning("PDF 表格检测失败 page=%d error=%s", number, error)
        return []
    result: list[PdfTable] = []
    height = float(page.rect.height)
    for table in finder.tables:
        rows: list[tuple[str, ...]] = []
        try:
            extracted = table.extract() or []
        except Exception:  # noqa: BLE001
            extracted = []
        for row in extracted:
            values = tuple(_clean(cell or "") for cell in row)
            rows.append(values)
        while rows and not any(rows[0]):
            rows.pop(0)
        while rows and not any(rows[-1]):
            rows.pop()
        if not rows or max((len(row) for row in rows), default=0) < 2:
            continue
        bbox = tuple(float(value) for value in table.bbox)
        result.append(
            PdfTable(
                page=number,
                page_height=height,
                bbox=bbox,
                rows=tuple(rows),
                columns=_column_bounds(table),
                pages=(number,),
                regions=((number, bbox),),
            )
        )
    return result


def _column_bounds(table: Any) -> tuple[float, ...]:
    try:
        cells = list(table.rows[0].cells)
    except Exception:  # noqa: BLE001
        return ()
    if not cells:
        return ()
    bounds = [float(cell[0]) for cell in cells]
    bounds.append(float(cells[-1][2]))
    return tuple(bounds)


def _columns_match(left: PdfTable, right: PdfTable) -> bool:
    if not left.columns or not right.columns:
        return False
    if len(left.columns) != len(right.columns):
        return False
    return all(
        abs(a - b) <= COLUMN_TOLERANCE for a, b in zip(left.columns, right.columns, strict=False)
    )


def _merge_cross_page_tables(
    tables: list[PdfTable],
    content_top: dict[int, float],
) -> list[PdfTable]:
    """把跨页的一对“表头 + 表体”还原成一张逻辑表。

    两种情形：
    - 下一页重复了表头：按表头相似度合并（要求下一页表格上方没有正文，
      否则同表头的两张不同表会被误并）；
    - 表头单独留在上一页页底、表体整块在下一页页首且未重复表头：
      以列边界对齐作为判据，把表体全部并入。
    """
    merged: list[PdfTable] = []
    for table in tables:
        if merged:
            previous = merged[-1]
            continues = (
                table.page == previous.last_page + 1
                and previous.bbox[3] >= previous.page_height * PAGE_BOTTOM_RATIO
                and table.bbox[1] <= table.page_height * PAGE_TOP_RATIO
                and _is_first_content(table, content_top)
            )
            if continues and previous.col_count == table.col_count:
                same_header = (
                    bool(previous.header)
                    and _similarity(previous.header, table.header) >= HEADER_SIMILARITY_MIN
                )
                if same_header:
                    merged[-1] = _extend_table(previous, table, table.rows[1:])
                    continue
                if len(previous.rows) == 1 and _columns_match(previous, table):
                    merged[-1] = _extend_table(previous, table, table.rows)
                    continue
        merged.append(table)
    return merged


def _is_first_content(table: PdfTable, content_top: dict[int, float]) -> bool:
    top = content_top.get(table.page)
    if top is None:
        return True
    return table.bbox[1] <= top + 2.0


def _extend_table(
    previous: PdfTable,
    table: PdfTable,
    body: tuple[tuple[str, ...], ...],
) -> PdfTable:
    return PdfTable(
        page=previous.page,
        page_height=previous.page_height,
        bbox=previous.bbox,
        rows=previous.rows + tuple(body),
        columns=previous.columns,
        pages=previous.pages + table.pages,
        regions=previous.regions + table.regions,
    )


def _brace_delta(text: str) -> int:
    stripped = text.strip()
    if not stripped:
        return 0
    delta = 0
    in_string = False
    escaped = False
    for char in stripped:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            delta += 1
        elif char in "}]":
            delta -= 1
    return delta


def _detect_code_blocks(lines: list[PdfLine]) -> list[PdfCodeBlock]:
    blocks: list[PdfCodeBlock] = []
    index = 0
    while index < len(lines):
        head = lines[index].text.strip()
        if not head.startswith("{"):
            index += 1
            continue
        depth = _brace_delta(head)
        if depth <= 0:
            index += 1
            continue
        start = index
        end = index
        cursor = index + 1
        while cursor < len(lines) and depth > 0:
            depth += _brace_delta(lines[cursor].text)
            end = cursor
            cursor += 1
        if depth == 0 and end - start + 1 >= CODE_BLOCK_MIN_LINES:
            window = lines[start : end + 1]
            blocks.append(
                PdfCodeBlock(
                    page=lines[start].page,
                    bbox=(
                        min(line.bbox[0] for line in window),
                        min(line.bbox[1] for line in window),
                        max(line.bbox[2] for line in window),
                        max(line.bbox[3] for line in window),
                    ),
                    lines=tuple(line.text for line in window),
                    start=lines[start].order,
                    end=lines[end].order,
                )
            )
            index = end + 1
            continue
        index += 1
    return blocks


# ---------------------------------------------------------------------------
# docx 侧结构
# ---------------------------------------------------------------------------


@dataclass
class DocxItem:
    index: int
    kind: str
    element: Any
    text: str
    rows: list[list[str]]


def _docx_items(document: Any) -> list[DocxItem]:
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    items: list[DocxItem] = []
    for index, child in enumerate(document.element.body.iterchildren()):
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = _clean(Paragraph(child, document).text)
            items.append(DocxItem(index, "paragraph", child, text, []))
        elif tag == "tbl":
            table = Table(child, document)
            rows = [[_clean(cell.text) for cell in row.cells] for row in table.rows]
            joined = _clean(" ".join(value for row in rows for value in row))
            items.append(DocxItem(index, "table", child, joined, rows))
    return items


def _row_count(item: DocxItem) -> int:
    return len(item.rows)


def _col_count(rows: list[list[str]]) -> int:
    return max((len(row) for row in rows), default=0)


def _is_code_slot(item: DocxItem) -> bool:
    return item.kind == "table" and _row_count(item) == 1 and _col_count(item.rows) == 1


def _is_heading_slot(item: DocxItem) -> bool:
    if item.kind != "table" or _row_count(item) != 1 or _col_count(item.rows) != 2:
        return False
    first, second = item.rows[0][0], item.rows[0][1]
    return bool(_HEADING_NUMBER_RE.match(first)) and bool(second)


@dataclass(frozen=True)
class _SlotAnchor:
    kind: str
    number: str
    title: str
    text: str


def _slot_anchor(items: list[DocxItem], position: int) -> tuple[_SlotAnchor, int] | None:
    for cursor in range(position - 1, -1, -1):
        item = items[cursor]
        if item.kind == "paragraph":
            text = item.text
            if not text or _PAGE_NUMBER_RE.match(text):
                continue
            if _EXAMPLE_RE.search(text):
                return _SlotAnchor("text", "", "", text), cursor
            if _PARAGRAPH_HEADING_RE.match(text) and len(text) <= 40:
                return _SlotAnchor("text", "", "", text), cursor
            continue
        if _is_heading_slot(item):
            return _SlotAnchor("heading", item.rows[0][0], item.rows[0][1], ""), cursor
    return None


def _find_anchor_position(
    lines: list[PdfLine],
    anchor: _SlotAnchor,
    start: int,
) -> int | None:
    if anchor.kind == "heading":
        number = _normalize(anchor.number)
        title = _normalize(anchor.title)
        if not title:
            return None
        for index in range(start, len(lines) - 1):
            if _normalize(lines[index].text) == number and title in _normalize(
                lines[index + 1].text
            ):
                return lines[index].order
        return None
    target = _normalize(anchor.text)
    if len(target) < 4:
        return None
    for index in range(start, len(lines)):
        if target in _normalize(lines[index].text):
            return lines[index].order
    return None


# ---------------------------------------------------------------------------
# 补偿计划
# ---------------------------------------------------------------------------


@dataclass
class RepairAction:
    kind: str
    page: int
    bbox: tuple[float, float, float, float]
    confidence: float
    anchor: str
    target: dict[str, Any]
    payload: list[Any] = field(default_factory=list)
    detail: str = ""

    def as_dict(self, *, applied: bool) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "channel": CHANNEL,
            "page": self.page,
            "bbox": [round(value, 1) for value in self.bbox],
            "confidence": round(self.confidence, 2),
            "anchor": self.anchor,
            "target": self.target,
            "detail": self.detail,
            "applied": applied,
            "content": self.payload,
        }


@dataclass
class RepairPlan:
    actions: list[RepairAction]
    pending: list[RepairAction]
    unresolved: list[dict[str, Any]]
    summary: dict[str, Any]


def plan_pdf_repairs(pdf_path: str | Path, docx_path: str | Path) -> RepairPlan:
    from docx import Document

    evidence = extract_pdf_evidence(pdf_path)
    document = Document(str(docx_path))
    items = _docx_items(document)
    docx_grams = _docx_grams(items)
    repeated = _repeated_paragraphs(items)

    actions: list[RepairAction] = []
    pending: list[RepairAction] = []
    unresolved: list[dict[str, Any]] = []

    table_actions = _plan_table_repairs(evidence.tables, items, repeated, pending)
    actions.extend(table_actions)

    code_actions, code_slots = _plan_code_repairs(evidence, items, pending)
    actions.extend(code_actions)

    actions.extend(
        _plan_paragraph_repairs(
            evidence,
            items,
            docx_grams,
            unresolved=unresolved,
        )
    )

    merged_targets = {
        int(action.target.get("index", -1))
        for action in table_actions
        if action.kind == "table_merge"
    }
    actions.extend(_plan_pseudo_flatten(items, code_slots, merged_targets))

    summary = {
        "tableRows": sum(len(action.payload) for action in actions if action.kind == "table_rows"),
        "tableMerges": sum(1 for action in actions if action.kind == "table_merge"),
        "codeBlocks": sum(1 for action in actions if action.kind == "code_block"),
        "paragraphs": sum(len(action.payload) for action in actions if action.kind == "paragraphs"),
        "flattenedHeadingTables": sum(
            1 for action in actions if action.kind == "flatten_heading"
        ),
        "flattenedCodeBlocks": sum(
            1 for action in actions if action.kind == "flatten_code_block"
        ),
        "pending": len(pending),
        "unresolved": len(unresolved),
    }
    return RepairPlan(actions=actions, pending=pending, unresolved=unresolved, summary=summary)


def _docx_grams(items: list[DocxItem]) -> set[str]:
    grams: set[str] = set()
    for item in items:
        normalized = _normalize(item.text)
        if normalized:
            grams |= _grams(normalized)
    return grams


def _repeated_paragraphs(items: list[DocxItem]) -> set[str]:
    counts: dict[str, int] = {}
    for item in items:
        if item.kind != "paragraph" or not item.text or len(item.text) > MARGINAL_TEXT_MAX_CHARS:
            continue
        counts[item.text] = counts.get(item.text, 0) + 1
    return {text for text, count in counts.items() if count >= 2}


def _is_marginal(text: str, repeated: set[str]) -> bool:
    if not text:
        return True
    if _PAGE_NUMBER_RE.match(text):
        return True
    return len(text) <= MARGINAL_TEXT_MAX_CHARS and text in repeated


def _continuation_group(
    target: DocxItem,
    items: list[DocxItem],
    repeated: set[str],
) -> list[DocxItem]:
    """找出紧随 target 之后的续页表（中间只隔页眉页脚、同列数）。"""
    positions = {item.index: position for position, item in enumerate(items)}
    position = positions[target.index]
    columns = _col_count(target.rows)
    group = [target]
    for item in items[position + 1 :]:
        if item.kind == "paragraph":
            if _is_marginal(item.text, repeated):
                continue
            break
        if item.kind == "table":
            if _is_heading_slot(item) or _col_count(item.rows) != columns:
                break
            group.append(item)
    return group


def _plan_table_repairs(
    tables: list[PdfTable],
    items: list[DocxItem],
    repeated: set[str],
    pending: list[RepairAction],
) -> list[RepairAction]:
    actions: list[RepairAction] = []
    used: set[int] = set()
    merged_targets: set[int] = set()
    for table in tables:
        if len(table.rows) < 2:
            continue
        target = _match_docx_table(table, items, used, merged_targets)
        if target is None:
            continue
        group = _continuation_group(target, items, repeated)
        group_grams = _grams(_normalize(" ".join(v for item in group for row in item.rows for v in row)))
        group_rows = {_normalize("".join(row)) for item in group for row in item.rows}
        header_similarity = _similarity(table.header, _normalize("".join(target.rows[0])))
        header_similarity = max(header_similarity, HEADER_SIMILARITY_MIN)
        page, bbox = table.last_region

        missing: list[list[str]] = []
        for row in table.rows[1:]:
            normalized = _normalize("".join(row))
            if not normalized or normalized in group_rows:
                continue
            hit = _containment(_grams(normalized), group_grams)
            if hit >= ALREADY_PRESENT_HIT:
                continue
            action = RepairAction(
                kind="table_rows",
                page=page,
                bbox=bbox,
                confidence=min(0.99, header_similarity),
                anchor=table.header[:60],
                target={
                    "index": target.index,
                    "kind": "table",
                    "rows": len(target.rows),
                    "cols": _col_count(target.rows),
                },
                payload=[list(row)],
                detail=f"第 {page} 页表体按表头补入",
            )
            if CONFLICT_HIT <= hit < ALREADY_PRESENT_HIT:
                pending.append(action)
                continue
            missing.append(list(row))

        if missing:
            actions.append(
                RepairAction(
                    kind="table_rows",
                    page=page,
                    bbox=bbox,
                    confidence=min(0.99, header_similarity),
                    anchor=table.header[:60],
                    target={
                        "index": target.index,
                        "kind": "table",
                        "rows": len(target.rows),
                        "cols": _col_count(target.rows),
                    },
                    payload=missing,
                    detail=f"第 {page} 页表体缺失 {len(missing)} 行，按表头对齐回原表",
                )
            )
            used.add(target.index)
            continue

        # 表头和表体被 page break 拆成两张 docx 表：合并回一张。
        if len(group) > 1 and sum(_row_count(item) for item in group) == len(table.rows):
            extras = [item for item in group[1:]]
            actions.append(
                RepairAction(
                    kind="table_merge",
                    page=page,
                    bbox=bbox,
                    confidence=min(0.99, header_similarity),
                    anchor=table.header[:60],
                    target={
                        "index": target.index,
                        "kind": "table",
                        "rows": len(target.rows),
                        "cols": _col_count(target.rows),
                        "merge": [item.index for item in extras],
                    },
                    payload=[list(row) for item in extras for row in item.rows],
                    detail=f"第 {page} 页表格被 page break 拆成 {len(group)} 张，按表头合并",
                )
            )
            merged_targets.update(item.index for item in extras)
        used.add(target.index)
    return actions


def _match_docx_table(
    table: PdfTable,
    items: list[DocxItem],
    used: set[int],
    merged_targets: set[int],
) -> DocxItem | None:
    body = _normalize("".join(value for row in table.rows[1:] for value in row))
    body_grams = _grams(body)
    best: tuple[tuple[float, float, int, int], DocxItem] | None = None
    for item in items:
        if item.kind != "table" or item.index in used or item.index in merged_targets:
            continue
        if not item.rows or _col_count(item.rows) != table.col_count:
            continue
        if _row_count(item) < 2 and table.col_count < 3:
            continue
        header_similarity = _similarity(table.header, _normalize("".join(item.rows[0])))
        if header_similarity < HEADER_SIMILARITY_MIN:
            continue
        body_hit = _containment(body_grams, _grams(_normalize(item.text)))
        gap = abs(_row_count(item) - len(table.rows))
        candidate = (round(header_similarity, 3), round(body_hit, 3), -gap, -item.index)
        if best is None or candidate > best[0]:
            best = (candidate, item)
    return best[1] if best is not None else None


def _plan_code_repairs(
    evidence: PdfEvidence,
    items: list[DocxItem],
    pending: list[RepairAction],
) -> tuple[list[RepairAction], dict[int, DocxItem]]:
    actions: list[RepairAction] = []
    slots: dict[int, DocxItem] = {}
    used_blocks: set[int] = set()
    cursor = 0
    for position, item in enumerate(items):
        if not _is_code_slot(item):
            continue
        slots[item.index] = item
        if item.text:
            continue
        resolved = _slot_anchor(items, position)
        if resolved is None:
            continue
        anchor, anchor_position = resolved
        start = _find_anchor_position(evidence.lines, anchor, cursor)
        if start is None:
            continue
        block_index = next(
            (
                index
                for index, block in enumerate(evidence.blocks)
                if block.start > start and index not in used_blocks
            ),
            None,
        )
        if block_index is None:
            continue
        block = evidence.blocks[block_index]
        used_blocks.add(block_index)
        cursor = block.end + 1

        # 只和“锚点与空表之间”的 docx 内容比，避免多个接口的相同样例互相判重。
        window = " ".join(
            entry.text for entry in items[anchor_position + 1 : position] if entry.text
        )
        hit = _containment(_grams(_normalize(block.text)), _grams(_normalize(window)))
        if hit >= ALREADY_PRESENT_HIT:
            continue
        action = RepairAction(
            kind="code_block",
            page=block.page,
            bbox=block.bbox,
            confidence=0.9 if _EXAMPLE_RE.search(anchor.text) else 0.8,
            anchor=anchor.text or f"{anchor.number} {anchor.title}",
            target={
                "index": item.index,
                "kind": "table",
                "rows": 1,
                "cols": 1,
                "replaces": "empty-cell",
            },
            payload=[block.text],
            detail=f"第 {block.page} 页 JSON 代码块整块补入（原为空 1x1 表）",
        )
        if CONFLICT_HIT <= hit < ALREADY_PRESENT_HIT:
            pending.append(action)
            continue
        actions.append(action)
    return actions, slots


def _plan_paragraph_repairs(
    evidence: PdfEvidence,
    items: list[DocxItem],
    docx_grams: set[str],
    *,
    unresolved: list[dict[str, Any]],
) -> list[RepairAction]:
    covered = _covered_orders(evidence)
    lost = [
        line
        for line in evidence.lines
        if line.order not in covered
        and len(_normalize(line.text)) >= LOST_LINE_MIN_CHARS
        and _containment(_grams(_normalize(line.text)), docx_grams) < LOST_LINE_HIT_MAX
    ]
    if not lost:
        return []

    runs: list[list[PdfLine]] = []
    for line in lost:
        if runs and line.order == runs[-1][-1].order + 1:
            runs[-1].append(line)
        else:
            runs.append([line])

    actions: list[RepairAction] = []
    for run in runs:
        anchor_line = _previous_line(evidence.lines, run[0].order)
        anchor_item = _locate_docx_item(items, anchor_line)
        if anchor_item is None:
            unresolved.append(
                {
                    "page": run[0].page,
                    "bbox": [round(value, 1) for value in run[0].bbox],
                    "text": " ".join(line.text for line in run)[:200],
                    "reason": "找不到可对齐的 docx 锚点",
                }
            )
            continue
        actions.append(
            RepairAction(
                kind="paragraphs",
                page=run[0].page,
                bbox=(
                    min(line.bbox[0] for line in run),
                    min(line.bbox[1] for line in run),
                    max(line.bbox[2] for line in run),
                    max(line.bbox[3] for line in run),
                ),
                confidence=0.9,
                anchor=anchor_item.text[:60],
                target={
                    "index": anchor_item.index,
                    "kind": anchor_item.kind,
                    "rows": len(anchor_item.rows),
                    "cols": _col_count(anchor_item.rows) if anchor_item.rows else 0,
                    "position": "after",
                },
                payload=[line.text for line in run],
                detail=f"第 {run[0].page} 页正文续文补回锚点之后",
            )
        )
    return actions


def _covered_orders(evidence: PdfEvidence) -> set[int]:
    """表格区域与所有 JSON 代码块行都不参与“正文续文”补偿。"""
    covered: set[int] = set()
    for block in evidence.blocks:
        covered.update(range(block.start, block.end + 1))
    for table in evidence.tables:
        for page, bbox in table.regions:
            for line in evidence.lines:
                if line.page != page:
                    continue
                cx = (line.bbox[0] + line.bbox[2]) / 2
                cy = (line.bbox[1] + line.bbox[3]) / 2
                if bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]:
                    covered.add(line.order)
    return covered


def _previous_line(lines: list[PdfLine], order: int) -> PdfLine | None:
    if order <= 0 or order > len(lines):
        return None
    return lines[order - 1]


def _locate_docx_item(items: list[DocxItem], anchor_line: PdfLine | None) -> DocxItem | None:
    if anchor_line is None:
        return None
    target = _normalize(anchor_line.text)
    if len(target) < LOST_LINE_MIN_CHARS:
        return None
    best: tuple[float, int, DocxItem] | None = None
    for item in items:
        if not item.text or _PAGE_NUMBER_RE.match(item.text):
            continue
        hit = _containment(_grams(target), _grams(_normalize(item.text)))
        if hit < 0.8:
            continue
        candidate = (hit, item.index, item)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    return best[2] if best is not None else None


def _plan_pseudo_flatten(
    items: list[DocxItem],
    code_slots: dict[int, DocxItem],
    merged_targets: set[int],
) -> list[RepairAction]:
    """把 pdf2docx 的伪表拆回段落：1x2 章节标题、1x1 代码块。

    这些对象在 PDF 里是标题/代码样例，不是表格；保留会污染表格精度，也会
    让章节归属落到表格里。文本内容原样保留到段落，不丢字。
    """
    actions: list[RepairAction] = []
    for item in items:
        if item.kind != "table" or item.index in merged_targets:
            continue
        if _is_heading_slot(item):
            text = _clean(f"{item.rows[0][0]} {item.rows[0][1]}")
            actions.append(
                RepairAction(
                    kind="flatten_heading",
                    page=0,
                    bbox=(0.0, 0.0, 0.0, 0.0),
                    confidence=1.0,
                    anchor=text[:60],
                    target={"index": item.index, "kind": "table", "rows": 1, "cols": 2},
                    payload=[text],
                    detail="1x2 章节标题伪表扁平化为段落",
                )
            )
            continue
        if _is_code_slot(item):
            actions.append(
                RepairAction(
                    kind="flatten_code_block",
                    page=0,
                    bbox=(0.0, 0.0, 0.0, 0.0),
                    confidence=1.0,
                    anchor=(item.text or "empty")[:60],
                    target={"index": item.index, "kind": "table", "rows": 1, "cols": 1},
                    payload=[item.text],
                    detail="1x1 代码块伪表扁平化为段落",
                )
            )
    return actions


# ---------------------------------------------------------------------------
# 应用补偿
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RepairResult:
    path: Path
    repaired: bool
    cache_hit: bool
    duration_ms: float
    report: dict[str, Any]


def repair_pdf_document(
    pdf_path: str | Path,
    docx_path: str | Path,
    output_path: str | Path,
    *,
    report_path: str | Path | None = None,
) -> RepairResult:
    """跑一次补偿：计划 -> 落盘新 docx -> 报告。异常时清理半成品并抛出。"""
    from docx import Document

    started = time.monotonic()
    source = Path(docx_path)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")

    plan = plan_pdf_repairs(pdf_path, source)
    applied_actions: list[dict[str, Any]] = []
    repaired = False
    try:
        if plan.actions:
            document = Document(str(source))
            items = _docx_items(document)
            applied_actions = _apply_actions(document, items, plan.actions)
            document.save(str(temporary))
            temporary.replace(output)
            repaired = True
        duration = (time.monotonic() - started) * 1000
        report = _build_report(
            pdf_path, source, output if repaired else None, plan, applied_actions, duration
        )
        if report_path is not None:
            _write_json(Path(report_path), report)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return RepairResult(
        path=output if repaired else source,
        repaired=repaired,
        cache_hit=False,
        duration_ms=duration,
        report=report,
    )


def _apply_actions(
    document: Any,
    items: list[DocxItem],
    actions: list[RepairAction],
) -> list[dict[str, Any]]:
    from docx.table import Table

    by_index = {item.index: item for item in items}
    applied: list[dict[str, Any]] = []
    for action in actions:
        target = by_index.get(int(action.target.get("index", -1)))
        if target is None:
            continue
        if action.kind == "table_rows":
            table = Table(target.element, document)
            for row in action.payload:
                _append_row(table, row)
            applied.append(action.as_dict(applied=True))
            continue
        if action.kind == "table_merge":
            table = Table(target.element, document)
            for row in action.payload:
                _append_row(table, row)
            for extra in action.target.get("merge", []):
                element = by_index[int(extra)].element
                element.getparent().remove(element)
            applied.append(action.as_dict(applied=True))
            continue
        if action.kind == "code_block":
            table = Table(target.element, document)
            table.cell(0, 0).text = str(action.payload[0])
            applied.append(action.as_dict(applied=True))
            continue
        if action.kind == "paragraphs":
            for text in reversed(action.payload):
                paragraph = document.add_paragraph(str(text))
                target.element.addnext(paragraph._element)
            applied.append(action.as_dict(applied=True))
            continue
        if action.kind in {"flatten_heading", "flatten_code_block"}:
            table = Table(target.element, document)
            if action.kind == "flatten_heading":
                cells = [table.cell(0, column).text for column in range(len(table.columns))]
                text = _clean(" ".join(cells))
            else:
                text = _clean(table.cell(0, 0).text)
            if text:
                paragraph = document.add_paragraph(text)
                target.element.addnext(paragraph._element)
            target.element.getparent().remove(target.element)
            applied.append(action.as_dict(applied=True))
    return applied


def _append_row(table: Any, row: list[str]) -> None:
    cells = table.add_row().cells
    for position, value in enumerate(list(row)[: len(cells)]):
        cells[position].text = str(value)


def _build_report(
    pdf_path: str | Path,
    source_docx: Path,
    output_docx: Path | None,
    plan: RepairPlan,
    applied_actions: list[dict[str, Any]],
    duration_ms: float,
) -> dict[str, Any]:
    return {
        "schemaVersion": REPAIR_SCHEMA_VERSION,
        "generatedAt": datetime.now(UTC).isoformat(),
        "channel": CHANNEL,
        "durationMs": round(duration_ms, 1),
        "source": {
            "pdf": Path(pdf_path).name,
            "docx": source_docx.name,
            "docxSha256": _sha256_file(source_docx),
            "docxBytes": source_docx.stat().st_size,
        },
        "repaired": (
            {
                "path": output_docx.name,
                "sha256": _sha256_file(output_docx),
                "bytes": output_docx.stat().st_size,
            }
            if output_docx is not None and output_docx.is_file()
            else None
        ),
        "summary": plan.summary,
        "applied": applied_actions,
        "pendingConfirmations": [action.as_dict(applied=False) for action in plan.pending],
        "unresolved": plan.unresolved,
    }


def load_cached_repair(cache_dir: str | Path, source_docx: str | Path) -> RepairResult | None:
    """读取已落盘的补偿产物；源 docx 未变且校验和一致才复用。"""
    cache = Path(cache_dir)
    manifest_path = cache / REPAIR_MANIFEST_NAME
    if not manifest_path.is_file():
        return None
    try:
        report = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if report.get("schemaVersion") != REPAIR_SCHEMA_VERSION:
        return None
    source = Path(source_docx)
    if report.get("source", {}).get("docxSha256") != _sha256_file(source):
        return None
    repaired_info = report.get("repaired")
    if not repaired_info:
        return RepairResult(
            path=source,
            repaired=False,
            cache_hit=True,
            duration_ms=float(report.get("durationMs") or 0),
            report=report,
        )
    repaired_path = cache / str(repaired_info.get("path") or REPAIRED_DOCX_NAME)
    if not repaired_path.is_file():
        return None
    if repaired_info.get("sha256") != _sha256_file(repaired_path):
        return None
    return RepairResult(
        path=repaired_path,
        repaired=True,
        cache_hit=True,
        duration_ms=float(report.get("durationMs") or 0),
        report=report,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
