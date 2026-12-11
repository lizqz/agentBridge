from __future__ import annotations

import base64
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.reading_flow import build_reading_flow  # noqa: E402
from ir_pipeline.document import load_document_evidence  # noqa: E402

# A 1x1 PNG used only to create an inline drawing for the OCR channel.
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

_FIELD_HEADER = ("项目", "数据内容", "数据类型", "说明")
_FIELD_ROWS = (
    ("输入", "身份证号", "String(18)", "证件号码"),
    ("输入", "姓名", "String(30)", "借款人姓名"),
)

OCEAN_OCR_TEXT = "\n".join(
    [
        "接口代码：PERT001",
        "请求参数",
        "项目\t数据内容\t数据类型\t说明",
        "输入\t身份证号\tString(18)\t证件号码",
        "输入\t姓名\tString(30)\t借款人姓名",
    ]
)


def _fill_table(table, header, rows) -> None:
    for cell, value in zip(table.rows[0].cells, header):
        cell.text = value
    for row, values in zip(table.rows[1:], rows):
        for cell, value in zip(row.cells, values):
            cell.text = value


def _body_text(document: Document, texts: list[str]) -> None:
    for text in texts:
        document.add_paragraph(text)


def _table_xml(header, rows) -> str:
    def cell(value: str) -> str:
        return (
            "<w:tc><w:tcPr><w:tcW w:w=\"0\" w:type=\"auto\"/></w:tcPr>"
            f"<w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc>"
        )

    row_xml = "".join(
        "<w:tr>" + "".join(cell(value) for value in values) + "</w:tr>"
        for values in (header, *rows)
    )
    grid = "".join("<w:gridCol w:w=\"1200\"/>" for _ in header)
    return (
        "<w:tbl><w:tblPr><w:tblW w:w=\"0\" w:type=\"auto\"/></w:tblPr>"
        f"<w:tblGrid>{grid}</w:tblGrid>{row_xml}</w:tbl>"
    )


def _append_textbox(document: Document, texts: list[str], table_xml: str) -> None:
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in texts
    )
    xml = (
        f"<w:p {nsdecls('w')}><w:r><w:pict><w:txbxContent>"
        f"{paragraphs}{table_xml}"
        "</w:txbxContent></w:pict></w:r></w:p>"
    )
    document.element.body.append(parse_xml(xml))


def _save(document: Document, directory: str, name: str) -> Path:
    path = Path(directory) / name
    document.save(path)
    return path


class ReadingFlowNormalizationTests(unittest.TestCase):
    def test_top_level_table_has_block_id_matrix_and_source_anchor(self) -> None:
        document = Document()
        table = document.add_table(rows=3, cols=4)
        _fill_table(table, _FIELD_HEADER, _FIELD_ROWS)
        flow = build_reading_flow(document)

        tables = flow.tables()
        self.assertEqual(1, len(tables))
        block = tables[0]
        self.assertTrue(block.block_id.startswith("B"))
        self.assertTrue(block.anchor.startswith("docx:t"))
        self.assertIn(f"[[TABLE:{block.block_id}]]", flow.markdown)
        sidecar = flow.sidecar[0]
        self.assertEqual(block.block_id, sidecar["blockId"])
        self.assertGreaterEqual(sidecar["headerRows"], 1)
        self.assertEqual(3, sidecar["rowCount"])
        self.assertEqual(4, sidecar["columnCount"])
        self.assertEqual(list(_FIELD_HEADER), sidecar["rows"][0])
        self.assertEqual(list(_FIELD_ROWS[0]), sidecar["rows"][1])

    def test_merged_cells_keep_rowspan_and_colspan(self) -> None:
        document = Document()
        table = document.add_table(rows=2, cols=3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "合并表头"
        table.cell(1, 0).text = "a"
        table.cell(1, 1).text = "b"
        table.cell(1, 2).text = "c"
        flow = build_reading_flow(document)

        cells = flow.sidecar[0]["cells"]
        self.assertTrue(any(cell["colspan"] >= 2 for cell in cells))

    def test_nested_table_is_collected_in_order(self) -> None:
        document = Document()
        document.add_heading("嵌套接口（NEST001）", level=2)
        document.add_heading("请求参数", level=3)
        outer = document.add_table(rows=2, cols=2)
        outer.cell(0, 0).text = "外层"
        outer.cell(0, 1).text = "说明"
        inner = outer.cell(1, 1).add_table(rows=3, cols=4)
        _fill_table(inner, _FIELD_HEADER, _FIELD_ROWS)
        flow = build_reading_flow(document)

        self.assertEqual(2, len(flow.tables()))
        nested = flow.tables()[1]
        self.assertEqual(4, nested.table.column_count)
        self.assertEqual("身份证号", nested.table.rows[1][1])

        with tempfile.TemporaryDirectory() as directory:
            path = _save(document, directory, "nested.docx")
            evidence = load_document_evidence(path)
        self.assertTrue(
            any(
                table.get("transactionCode") == "NEST001"
                and any(row.get("字段名称") == "身份证号" for row in table["rows"])
                for table in evidence.field_tables
            )
        )

    def test_textbox_table_is_collected(self) -> None:
        document = Document()
        _append_textbox(
            document,
            ["接口代码：TBX001", "请求参数"],
            _table_xml(_FIELD_HEADER, _FIELD_ROWS),
        )
        flow = build_reading_flow(document)

        self.assertEqual(1, len(flow.tables()))

        with tempfile.TemporaryDirectory() as directory:
            path = _save(document, directory, "textbox.docx")
            evidence = load_document_evidence(path)
        self.assertTrue(
            any(
                table.get("transactionCode") == "TBX001"
                and any(row.get("字段名称") == "姓名" for row in table["rows"])
                for table in evidence.field_tables
            )
        )

    def test_figure_block_carries_ocr_text_and_confidence(self) -> None:
        document = Document()
        document.add_paragraph("图片接口（IMG001）")
        document.add_paragraph("请求参数")
        document.add_picture(BytesIO(_TINY_PNG))
        flow = build_reading_flow(
            document,
            ocr_callable=lambda _blob, _meta: ("图片表格文字", 0.88),
        )

        figures = [block for block in flow.blocks if block.kind == "figure"]
        self.assertEqual(1, len(figures))
        self.assertEqual("图片表格文字", figures[0].text)
        self.assertEqual(0.88, figures[0].figure["ocrConfidence"])
        self.assertIn("![figure]", flow.markdown)

    def test_pure_paragraph_delimited_rows_recover_columns(self) -> None:
        document = Document()
        document.add_heading("段落接口（PARA001）", level=2)
        document.add_heading("请求参数", level=3)
        _body_text(
            document,
            [
                "项目 | 数据内容 | 数据类型 | 说明",
                "输入 | 身份证号 | String(18) | 证件号码",
                "输入 | 姓名 | String(30) | 借款人姓名",
            ],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = _save(document, directory, "paragraph.docx")
            evidence = load_document_evidence(path)

        matches = [
            table
            for table in evidence.field_tables
            if table.get("transactionCode") == "PARA001"
        ]
        self.assertTrue(matches)
        names = {row.get("字段名称") for table in matches for row in table["rows"]}
        self.assertIn("身份证号", names)
        self.assertIn("姓名", names)


class MultiShapePerturbationTests(unittest.TestCase):
    """The same logical contract expressed in five shapes yields the same fields."""

    def _assert_perturbed_contract(self, path: Path, ocr: bool = False) -> None:
        evidence = load_document_evidence(
            path,
            ocr_callable=(
                lambda _blob, _meta: (OCEAN_OCR_TEXT, 0.92) if ocr else None
            ),
        )
        matches = [
            table
            for table in evidence.field_tables
            if table.get("transactionCode") == "PERT001"
        ]
        self.assertTrue(matches)
        names = {row.get("字段名称") for table in matches for row in table["rows"]}
        self.assertIn("身份证号", names)
        self.assertIn("姓名", names)

    def test_top_level_shape(self) -> None:
        document = Document()
        document.add_heading("扰动接口（PERT001）", level=2)
        document.add_heading("请求参数", level=3)
        table = document.add_table(rows=3, cols=4)
        _fill_table(table, _FIELD_HEADER, _FIELD_ROWS)
        with tempfile.TemporaryDirectory() as directory:
            self._assert_perturbed_contract(_save(document, directory, "top.docx"))

    def test_nested_shape(self) -> None:
        document = Document()
        document.add_heading("扰动接口（PERT001）", level=2)
        document.add_heading("请求参数", level=3)
        outer = document.add_table(rows=2, cols=2)
        outer.cell(0, 0).text = "外层"
        outer.cell(0, 1).text = "说明"
        inner = outer.cell(1, 1).add_table(rows=3, cols=4)
        _fill_table(inner, _FIELD_HEADER, _FIELD_ROWS)
        with tempfile.TemporaryDirectory() as directory:
            self._assert_perturbed_contract(
                _save(document, directory, "nested.docx")
            )

    def test_textbox_shape(self) -> None:
        document = Document()
        _append_textbox(
            document,
            ["接口代码：PERT001", "请求参数"],
            _table_xml(_FIELD_HEADER, _FIELD_ROWS),
        )
        with tempfile.TemporaryDirectory() as directory:
            self._assert_perturbed_contract(
                _save(document, directory, "textbox.docx")
            )

    def test_image_ocr_shape(self) -> None:
        document = Document()
        document.add_paragraph("扰动接口（PERT001）")
        document.add_picture(BytesIO(_TINY_PNG))
        with tempfile.TemporaryDirectory() as directory:
            self._assert_perturbed_contract(
                _save(document, directory, "image.docx"), ocr=True
            )

    def test_pure_paragraph_shape(self) -> None:
        document = Document()
        document.add_heading("扰动接口（PERT001）", level=2)
        document.add_heading("请求参数", level=3)
        _body_text(
            document,
            [
                "项目\t数据内容\t数据类型\t说明",
                "输入\t身份证号\tString(18)\t证件号码",
                "输入\t姓名\tString(30)\t借款人姓名",
            ],
        )
        with tempfile.TemporaryDirectory() as directory:
            self._assert_perturbed_contract(
                _save(document, directory, "paragraph.docx")
            )


if __name__ == "__main__":
    unittest.main()
