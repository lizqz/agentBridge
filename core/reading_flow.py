"""Normalize a DOCX reading flow into ordered structural blocks.

Word documents can hide tables inside text boxes (``w:txbxContent``), content
controls (``w:sdt``) and other tables. ``python-docx`` only exposes top-level
body elements, which makes downstream parsers miss those tables and take a
different extraction branch. This module walks the OOXML body recursively and
produces one ordered block sequence (heading / paragraph / table / figure /
pagebreak) that both the Markdown intermediate layer and the evidence loader
consume.

Tables are represented as block placeholders plus a sidecar JSON record that
keeps the 2-D cell matrix, rowspan/colspan and the source anchor. The Markdown
text never collapses a table into a GFM pipe table, so merged cells survive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from docx.document import Document as DocumentType
from docx.table import Table
from docx.text.paragraph import Paragraph

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
V_NS = "urn:schemas-microsoft-com:vml"

#: 归一化实现标识；写入解析诊断日志，用于确认内网部署的是哪一版读取链路。
PIPELINE_SIGNATURE = "recursive-v2"

_W_P = f"{{{W_NS}}}p"
_W_TBL = f"{{{W_NS}}}tbl"
_W_TR = f"{{{W_NS}}}tr"
_W_TC = f"{{{W_NS}}}tc"
_W_TCPR = f"{{{W_NS}}}tcPr"
_W_SDT = f"{{{W_NS}}}sdt"
_W_SDT_CONTENT = f"{{{W_NS}}}sdtContent"
_W_TXBX = f"{{{W_NS}}}txbxContent"
_W_T = f"{{{W_NS}}}t"
_W_TAB = f"{{{W_NS}}}tab"
_W_BR = f"{{{W_NS}}}br"
_W_CR = f"{{{W_NS}}}cr"
_W_LAST_RENDERED_BREAK = f"{{{W_NS}}}lastRenderedPageBreak"
_W_GRID_SPAN = f"{{{W_NS}}}gridSpan"
_W_VMERGE = f"{{{W_NS}}}vMerge"
_W_VAL = f"{{{W_NS}}}val"
_MC_ALTERNATE = f"{{{MC_NS}}}AlternateContent"
_MC_CHOICE = f"{{{MC_NS}}}Choice"
_MC_FALLBACK = f"{{{MC_NS}}}Fallback"
_A_BLIP = f"{{{A_NS}}}blip"
_R_EMBED = f"{{{R_NS}}}embed"
_R_ID = f"{{{R_NS}}}id"
_V_IMAGEDATA = f"{{{V_NS}}}imagedata"

_HEADING_STYLE_RE = re.compile(r"(?:heading|标题)\s*(\d+)", re.IGNORECASE)
_HEADER_HINT_TOKENS = (
    "字段",
    "参数",
    "项目",
    "名称",
    "类型",
    "说明",
    "描述",
    "必填",
    "必须",
    "序号",
    "节点",
    "数据",
    "方向",
    "备注",
    "含义",
)


@dataclass
class TableCell:
    """One grid cell. Spanning cells repeat their text in the expanded rows."""

    text: str = ""
    rowspan: int = 1
    colspan: int = 1
    row: int = 0
    col: int = 0
    continued: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "col": self.col,
            "text": self.text,
            "rowspan": self.rowspan,
            "colspan": self.colspan,
            "continued": self.continued,
        }


@dataclass
class TableBlockData:
    block_id: str
    anchor: str
    header_rows: int
    rows: list[list[str]]
    cells: list[TableCell]
    row_count: int
    column_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "blockId": self.block_id,
            "type": "table",
            "anchor": self.anchor,
            "headerRows": self.header_rows,
            "rowCount": self.row_count,
            "columnCount": self.column_count,
            "cells": [cell.as_dict() for cell in self.cells],
            "rows": self.rows,
        }


@dataclass
class ReadingBlock:
    block_id: str
    kind: str
    anchor: str
    ordinal: int
    text: str = ""
    level: int | None = None
    table: TableBlockData | None = None
    figure: dict[str, Any] | None = None
    element: Any = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "blockId": self.block_id,
            "type": self.kind,
            "anchor": self.anchor,
            "ordinal": self.ordinal,
        }
        if self.level is not None:
            payload["level"] = self.level
        if self.text:
            payload["text"] = self.text
        if self.table is not None:
            payload["table"] = self.table.as_dict()
        if self.figure is not None:
            payload["figure"] = self.figure
        return payload


@dataclass
class ReadingFlow:
    blocks: list[ReadingBlock] = field(default_factory=list)
    markdown: str = ""
    sidecar: list[dict[str, Any]] = field(default_factory=list)

    def paragraphs(self) -> list[ReadingBlock]:
        return [
            block
            for block in self.blocks
            if block.kind in {"heading", "paragraph", "figure"} and block.text
        ]

    def tables(self) -> list[ReadingBlock]:
        return [block for block in self.blocks if block.kind == "table"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "markdown": self.markdown,
            "sidecar": self.sidecar,
            "blocks": [block.as_dict() for block in self.blocks],
        }


def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _clean_text(value: str) -> str:
    return " ".join((value or "").replace("\xa0", " ").split())


def _flow_text(value: str) -> str:
    """Keep tabs so delimited rows can be re-aligned later."""
    text = (value or "").replace("\xa0", " ")
    text = re.sub(r"[ \u3000]+", " ", text)
    # 只去掉空格，不要吃掉行尾制表符：它可能代表一个空单元格。
    return text.strip(" \u3000")


def _paragraph_text(paragraph_element: Any) -> str:
    parts: list[str] = []

    def visit(element: Any) -> None:
        for child in element:
            tag = child.tag
            if tag == _W_TXBX:
                # Text box content is emitted as its own blocks.
                continue
            if tag == _W_TBL:
                continue
            if tag == _W_T:
                parts.append(child.text or "")
            elif tag == _W_TAB:
                parts.append("\t")
            elif tag in {_W_BR, _W_CR, _W_LAST_RENDERED_BREAK}:
                parts.append("\n")
            else:
                visit(child)

    visit(paragraph_element)
    return _flow_text("".join(parts))


def _heading_level(paragraph: Paragraph) -> int | None:
    try:
        style_name = str(getattr(paragraph.style, "name", "") or "")
    except (AttributeError, KeyError, ValueError):
        style_name = ""
    match = _HEADING_STYLE_RE.search(style_name)
    if match:
        try:
            return max(1, int(match.group(1)))
        except ValueError:
            return 1
    if style_name.casefold() in {"title", "标题"}:
        return 1
    return None


def _has_page_break(paragraph_element: Any) -> bool:
    for br in paragraph_element.iter(_W_BR):
        if (br.get(_W_VAL) or "").casefold() == "page":
            return True
    return paragraph_element.find(f".//{_W_LAST_RENDERED_BREAK}") is not None


def _textboxes_in(paragraph_element: Any) -> list[Any]:
    """Return text box containers without duplicating AlternateContent fallbacks."""
    selected: list[Any] = []
    seen: set[int] = set()

    def add(element: Any) -> None:
        marker = id(element)
        if marker not in seen:
            seen.add(marker)
            selected.append(element)

    for alternate in paragraph_element.iter(_MC_ALTERNATE):
        choice = alternate.find(_MC_CHOICE)
        fallback = alternate.find(_MC_FALLBACK)
        container = choice if choice is not None else fallback
        if container is not None:
            for textbox in container.iter(_W_TXBX):
                add(textbox)

    for textbox in paragraph_element.iter(_W_TXBX):
        ancestor = textbox.getparent()
        inside_alternate = False
        while ancestor is not None:
            if ancestor.tag == _MC_ALTERNATE:
                inside_alternate = True
                break
            ancestor = ancestor.getparent()
        if not inside_alternate:
            add(textbox)
    return selected


def _image_blobs(
    document: DocumentType, paragraph_element: Any
) -> Iterator[tuple[str | None, bytes | None]]:
    seen: set[str] = set()
    for blip in paragraph_element.iter(_A_BLIP):
        rel_id = blip.get(_R_EMBED)
        if not rel_id or rel_id in seen:
            continue
        seen.add(rel_id)
        blob = _related_blob(document, rel_id)
        yield rel_id, blob
    for image in paragraph_element.iter(_V_IMAGEDATA):
        rel_id = image.get(_R_ID)
        if not rel_id or rel_id in seen:
            continue
        seen.add(rel_id)
        blob = _related_blob(document, rel_id)
        yield rel_id, blob


def _related_blob(document: DocumentType, rel_id: str) -> bytes | None:
    try:
        part = document.part.related_parts[rel_id]
    except (KeyError, AttributeError):
        return None
    return getattr(part, "blob", None)


def _cell_text(cell_element: Any) -> str:
    texts: list[str] = []
    for child in cell_element:
        if child.tag == _W_P:
            text = _paragraph_text(child)
            if text:
                texts.append(text)
        elif child.tag == _W_SDT:
            content = child.find(_W_SDT_CONTENT)
            if content is None:
                continue
            for paragraph in content.iter(_W_P):
                text = _paragraph_text(paragraph)
                if text:
                    texts.append(text)
    return " ".join(texts)


def _cell_span(cell_element: Any) -> tuple[int, str | None]:
    properties = cell_element.find(_W_TCPR)
    colspan = 1
    vmerge: str | None = None
    if properties is not None:
        span = properties.find(_W_GRID_SPAN)
        if span is not None:
            try:
                colspan = max(1, int(span.get(_W_VAL) or "1"))
            except ValueError:
                colspan = 1
        merge = properties.find(_W_VMERGE)
        if merge is not None:
            vmerge = (merge.get(_W_VAL) or "continue").casefold()
    return colspan, vmerge


def _table_matrix(table_element: Any) -> tuple[list[TableCell], list[list[str]], int, int]:
    row_elements = table_element.findall(_W_TR)
    occupancy: list[list[int | None]] = []
    cells: list[TableCell] = []

    for row_index, row_element in enumerate(row_elements):
        occupancy.append([])
        column = 0
        for cell_element in row_element.findall(_W_TC):
            while (
                column < len(occupancy[row_index])
                and occupancy[row_index][column] is not None
            ):
                column += 1
            colspan, vmerge = _cell_span(cell_element)
            index: int | None = None
            if vmerge == "continue" and row_index > 0:
                for previous in range(row_index - 1, -1, -1):
                    if (
                        column < len(occupancy[previous])
                        and occupancy[previous][column] is not None
                    ):
                        index = occupancy[previous][column]
                        break
            if index is None:
                cells.append(
                    TableCell(
                        text=_cell_text(cell_element),
                        colspan=colspan,
                        row=row_index,
                        col=column,
                        continued=vmerge == "continue",
                    )
                )
                index = len(cells) - 1
            else:
                cells[index].colspan = max(cells[index].colspan, colspan)
            for offset in range(column, column + colspan):
                while len(occupancy[row_index]) <= offset:
                    occupancy[row_index].append(None)
                occupancy[row_index][offset] = index
            column += colspan

    column_count = max((len(row) for row in occupancy), default=0)
    rows: list[list[str]] = []
    row_counts: dict[int, int] = {}
    for row in occupancy:
        for index in {item for item in row if item is not None}:
            row_counts[index] = row_counts.get(index, 0) + 1
    for index, cell in enumerate(cells):
        cell.rowspan = row_counts.get(index, 1)
    for row in occupancy:
        values = [
            cells[index].text if index is not None else ""
            for index in row
        ]
        values.extend("" for _ in range(column_count - len(values)))
        rows.append(values)
    return cells, rows, len(rows), column_count


def _header_row_count(rows: list[list[str]]) -> int:
    count = 0
    for row in rows:
        values = [value.strip() for value in row if value.strip()]
        if not values:
            break
        short = all(len(value) <= 24 for value in values)
        hinted = any(
            token in value for value in values for token in _HEADER_HINT_TOKENS
        )
        if not short:
            break
        if hinted or count == 0 and all(len(value) <= 12 for value in values):
            count += 1
            continue
        break
    return count


class _FlowBuilder:
    def __init__(
        self,
        document: DocumentType,
        ocr_callable: Callable[[bytes, dict[str, Any]], Any] | None = None,
    ) -> None:
        self.document = document
        self.ocr_callable = ocr_callable
        self.blocks: list[ReadingBlock] = []
        self._block_counter = 0
        self._paragraph_ordinal = 0
        self._table_ordinal = 0

    def _block_id(self) -> str:
        self._block_counter += 1
        return f"B{self._block_counter:04d}"

    def _emit(self, **kwargs: Any) -> ReadingBlock:
        block = ReadingBlock(
            block_id=self._block_id(),
            ordinal=len(self.blocks) + 1,
            **kwargs,
        )
        self.blocks.append(block)
        return block

    def walk_container(self, container: Any) -> None:
        for child in list(container):
            tag = child.tag
            if tag == _W_P:
                self.add_paragraph(child)
            elif tag == _W_TBL:
                self.add_table(child)
            elif tag == _W_SDT:
                content = child.find(_W_SDT_CONTENT)
                if content is not None:
                    self.walk_container(content)
            elif tag in {
                f"{{{W_NS}}}customXml",
                _W_TXBX,
                _MC_CHOICE,
                _MC_FALLBACK,
            }:
                self.walk_container(child)
            elif tag == _MC_ALTERNATE:
                choice = child.find(_MC_CHOICE)
                fallback = child.find(_MC_FALLBACK)
                container = choice if choice is not None else fallback
                if container is not None:
                    self.walk_container(container)

    def add_paragraph(self, paragraph_element: Any) -> None:
        self._paragraph_ordinal += 1
        anchor = f"docx:p{self._paragraph_ordinal}"
        text = _paragraph_text(paragraph_element)
        if text:
            try:
                paragraph = Paragraph(paragraph_element, self.document)
            except (AttributeError, KeyError, ValueError):
                paragraph = None
            level = _heading_level(paragraph) if paragraph is not None else None
            if level is not None:
                self._emit(
                    kind="heading",
                    anchor=anchor,
                    text=text,
                    level=level,
                    element=paragraph,
                )
            else:
                self._emit(
                    kind="paragraph",
                    anchor=anchor,
                    text=text,
                    element=paragraph,
                )
        self._emit_figures(paragraph_element, anchor)
        if _has_page_break(paragraph_element):
            self._emit(kind="pagebreak", anchor=anchor)
        for textbox in _textboxes_in(paragraph_element):
            self.walk_container(textbox)

    def _emit_figures(self, paragraph_element: Any, anchor: str) -> None:
        for position, (rel_id, blob) in enumerate(
            _image_blobs(self.document, paragraph_element), start=1
        ):
            ocr_text = ""
            confidence = 0.0
            ocr_rows: list[list[str]] = []
            ocr_engine = ""
            ocr_error = ""
            if self.ocr_callable is not None and blob is not None:
                result = self.ocr_callable(
                    blob,
                    {"anchor": anchor, "relationshipId": rel_id, "position": position},
                )
                if isinstance(result, str):
                    ocr_text, confidence = result, 0.0
                elif isinstance(result, dict):
                    ocr_text = str(result.get("text") or "")
                    try:
                        confidence = float(result.get("confidence") or 0.0)
                    except (TypeError, ValueError):
                        confidence = 0.0
                    raw_rows = result.get("rows") or result.get("table") or []
                    if isinstance(raw_rows, list):
                        ocr_rows = [
                            [str(cell) for cell in row]
                            for row in raw_rows
                            if isinstance(row, (list, tuple))
                        ]
                    ocr_engine = str(result.get("engine") or "")
                    ocr_error = str(result.get("error") or "")
                    if not ocr_text and ocr_rows:
                        ocr_text = "\n".join(
                            "\t".join(row) for row in ocr_rows
                        )
                elif isinstance(result, (tuple, list)) and result:
                    ocr_text = str(result[0] or "")
                    if len(result) > 1:
                        try:
                            confidence = float(result[1])
                        except (TypeError, ValueError):
                            confidence = 0.0
            figure = {
                "relationshipId": rel_id,
                "ocrText": ocr_text,
                "ocrConfidence": confidence,
                "ocrRows": ocr_rows,
                "ocrEngine": ocr_engine,
                "ocrError": ocr_error,
            }
            self._emit(
                kind="figure",
                anchor=f"{anchor}#figure{position}",
                text=ocr_text,
                figure=figure,
            )

    def add_table(self, table_element: Any) -> None:
        self._table_ordinal += 1
        anchor = f"docx:t{self._table_ordinal}"
        cells, rows, row_count, column_count = _table_matrix(table_element)
        block_id = f"B{self._block_counter + 1:04d}"
        table_data = TableBlockData(
            block_id=block_id,
            anchor=anchor,
            header_rows=_header_row_count(rows),
            rows=rows,
            cells=cells,
            row_count=row_count,
            column_count=column_count,
        )
        try:
            table = Table(table_element, self.document)
        except (AttributeError, KeyError, ValueError):
            table = None
        self._emit(
            kind="table",
            anchor=anchor,
            text="\n".join(" | ".join(row) for row in rows),
            table=table_data,
            element=table,
        )
        for row_element in table_element.findall(_W_TR):
            for cell_element in row_element.findall(_W_TC):
                for child in cell_element:
                    if child.tag == _W_TBL:
                        self.add_table(child)
                    elif child.tag == _W_SDT:
                        content = child.find(_W_SDT_CONTENT)
                        if content is not None and content.find(f".//{_W_TBL}") is not None:
                            self.walk_container(content)
                    elif child.tag == _W_P:
                        self._emit_figures(child, anchor)
                        for textbox in _textboxes_in(child):
                            self.walk_container(textbox)


def iter_reading_blocks(
    document: DocumentType,
    *,
    ocr_callable: Callable[[bytes, dict[str, Any]], Any] | None = None,
) -> Iterator[ReadingBlock]:
    """Yield the recursive reading flow of a document in visual order."""
    builder = _FlowBuilder(document, ocr_callable)
    builder.walk_container(document.element.body)
    yield from builder.blocks


def iter_document_elements(document: DocumentType) -> Iterator[Any]:
    """Yield paragraph and table objects, including nested/text-box elements."""
    for block in iter_reading_blocks(document):
        if block.kind in {"heading", "paragraph"} and block.element is not None:
            yield block.element
        elif block.kind == "table" and block.element is not None:
            yield block.element


def build_reading_flow(
    document: DocumentType,
    *,
    ocr_callable: Callable[[bytes, dict[str, Any]], Any] | None = None,
) -> ReadingFlow:
    """Return the ordered blocks plus the Markdown/sidecar intermediate form."""
    blocks = list(iter_reading_blocks(document, ocr_callable=ocr_callable))
    markdown_lines: list[str] = []
    sidecar: list[dict[str, Any]] = []
    for block in blocks:
        markdown_lines.append(
            f"<!-- block:{block.block_id} kind:{block.kind} anchor:{block.anchor} -->"
        )
        if block.kind == "heading":
            markdown_lines.append(f"{'#' * (block.level or 1)} {block.text}")
        elif block.kind == "paragraph":
            markdown_lines.append(block.text)
        elif block.kind == "pagebreak":
            markdown_lines.append("---")
        elif block.kind == "figure":
            figure = block.figure or {}
            rel_id = figure.get("relationshipId") or ""
            markdown_lines.append(f"![figure]({rel_id})")
            if block.text:
                confidence = figure.get("ocrConfidence", 0.0)
                markdown_lines.append(
                    f"> OCR (confidence={confidence}): {block.text}"
                )
        elif block.kind == "table" and block.table is not None:
            markdown_lines.append(f"[[TABLE:{block.block_id}]]")
            sidecar.append(block.table.as_dict())
        markdown_lines.append("")
    markdown = "\n".join(markdown_lines).strip()
    return ReadingFlow(
        blocks=blocks,
        markdown=f"{markdown}\n" if markdown else "",
        sidecar=sidecar,
    )


__all__ = [
    "PIPELINE_SIGNATURE",
    "ReadingBlock",
    "ReadingFlow",
    "TableBlockData",
    "TableCell",
    "build_reading_flow",
    "iter_document_elements",
    "iter_reading_blocks",
]
