"""PDF 入口（MVP-C）的合成用例与对抗用例。

设计说明：
- 本仓库运行环境通常没有 LibreOffice/Word，无法真的把 docx 打印成 PDF，
  因此这里用 PyMuPDF 按“Word 导出的 PDF”版式合成 PDF（含页眉页脚、双行表头、
  跨页表、含 ``|`` 与 ``<br>`` 的枚举表、XML 示例），同时用 python-docx 写一份
  内容一致的 docx 作为 ground truth；
- 再跑真实的 pdf2docx 转换（子进程 worker），对“PDF vs 转换后 docx”和
  “PDF vs ground truth docx”两种组合分别断言指标；
- 对抗用例覆盖：图片化表格、加密、无文本层、超页数、转换超时/崩溃/产物损坏、
  并发同文件、开关关闭、硬拦截清理上传目录、docx 回归。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from docx import Document
from docx.shared import Pt
from fastapi.testclient import TestClient

from webapp import pdf_conversion, pdf_probe
from webapp.pdf_completeness import verify_pdf_against_docx
from webapp.pdf_conversion import PdfConversionError, convert_pdf_to_docx
from webapp.pdf_repair import load_cached_repair, repair_pdf_document

PAGE_WIDTH = 595.0
PAGE_HEIGHT = 842.0
MARGIN_X = 72.0
ROW_HEIGHT = 22.0

HEADER_TEXT = "ACME BANK INTERFACE SPECIFICATION"
FOOTER_TEXT = "Confidential - internal use only"

TABLE_1_ROWS = [
    ["Field", "Type", "Length", "Required"],
    ["字段", "类型", "长度", "必填"],
    ["amount", "DECIMAL", "18", "Y"],
    ["currency", "STRING", "3", "Y"],
    ["channel", "STRING", "2", "N"],
    ["remark", "STRING", "60", "N"],
    ["feeType", "STRING", "4", "N"],
    ["batchNo", "STRING", "12", "N"],
]
TABLE_2_HEADER = ["Field", "Type", "Length", "Required"]
TABLE_2_PAGE_1 = [
    ["code", "STRING", "2", "Y"],
    ["message", "STRING", "80", "N"],
    ["balance", "DECIMAL", "18", "Y"],
]
TABLE_2_PAGE_2 = [
    ["txnDate", "STRING", "8", "Y"],
    ["txnTime", "STRING", "6", "Y"],
    ["seqNo", "STRING", "10", "N"],
]
TABLE_3_ROWS = [
    ["Code", "Meaning", "Enum"],
    ["status", "处理状态", "00|01|02"],
    ["remark", "备注", "Line1<br>Line2"],
]
PARAGRAPH_TITLE = "2.1 Transaction TX_A request fields"
PARAGRAPH_BODY = "The request message carries the transaction code and the amount."
PARAGRAPH_TABLE_1 = "Table 1 lists the request fields with their data types."
PARAGRAPH_TABLE_2 = "Table 2 continues on the next page with the response fields."
PARAGRAPH_RESPONSE = "2.2 Response sample"
XML_REQUEST_LINES = ["<Request>", "<Amount>100.00</Amount>", "</Request>"]
XML_RESPONSE_LINE = "<Response><Status>00</Status></Response>"


def _insert(page: fitz.Page, x: float, y: float, text: str, size: float = 10.0) -> None:
    page.insert_text((x, y), text, fontsize=size, fontname="china-s")


def _draw_table(
    page: fitz.Page,
    x: float,
    y: float,
    widths: list[float],
    rows: list[list[str]],
) -> float:
    total_width = sum(widths)
    height = ROW_HEIGHT * len(rows)
    for index in range(len(rows) + 1):
        page.draw_line(
            (x, y + index * ROW_HEIGHT),
            (x + total_width, y + index * ROW_HEIGHT),
            width=0.8,
        )
    cursor = x
    page.draw_line((cursor, y), (cursor, y + height), width=0.8)
    for width in widths:
        cursor += width
        page.draw_line((cursor, y), (cursor, y + height), width=0.8)
    for row_index, row in enumerate(rows):
        cursor = x
        for cell_index, value in enumerate(row):
            if value:
                baseline = y + row_index * ROW_HEIGHT + ROW_HEIGHT - 7
                _insert(page, cursor + 3, baseline, value, size=8.5)
            if cell_index < len(widths):
                cursor += widths[cell_index]
    return y + height


def build_fixture_pdf(path: Path) -> None:
    """合成一份版式接近 Word 导出的 PDF。"""
    document = fitz.open()
    table_widths = [110.0, 90.0, 80.0, 80.0]

    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _insert(page, MARGIN_X, 30, HEADER_TEXT, size=8)
    _insert(page, MARGIN_X, PAGE_HEIGHT - 42, FOOTER_TEXT, size=8)
    _insert(page, PAGE_WIDTH - 60, PAGE_HEIGHT - 20, "- 1 -", size=9)
    _insert(page, MARGIN_X, 95, PARAGRAPH_TITLE, size=12)
    _insert(page, MARGIN_X, 120, PARAGRAPH_BODY, size=10)
    _insert(page, MARGIN_X, 142, PARAGRAPH_TABLE_1, size=10)
    _draw_table(page, MARGIN_X, 160, table_widths, TABLE_1_ROWS)
    for offset, line in enumerate(XML_REQUEST_LINES):
        _insert(page, MARGIN_X, 370 + offset * 14, line, size=9)
    _insert(page, MARGIN_X, 470, PARAGRAPH_TABLE_2, size=10)
    _draw_table(
        page,
        MARGIN_X,
        600,
        table_widths,
        [TABLE_2_HEADER, *TABLE_2_PAGE_1],
    )

    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _insert(page, MARGIN_X, 30, HEADER_TEXT, size=8)
    _insert(page, MARGIN_X, PAGE_HEIGHT - 42, FOOTER_TEXT, size=8)
    _insert(page, PAGE_WIDTH - 60, PAGE_HEIGHT - 20, "- 2 -", size=9)
    _draw_table(
        page,
        MARGIN_X,
        80,
        table_widths,
        [TABLE_2_HEADER, *TABLE_2_PAGE_2],
    )
    _insert(page, MARGIN_X, 230, PARAGRAPH_RESPONSE, size=12)
    _insert(page, MARGIN_X, 250, XML_RESPONSE_LINE, size=9)
    _draw_table(page, MARGIN_X, 280, [90.0, 130.0, 140.0], TABLE_3_ROWS)

    document.save(path)
    document.close()


def build_ground_truth_docx(path: Path) -> None:
    """与合成 PDF 内容一致的手工 docx，作为“docx→PDF”的源文档语义等价物。"""
    document = Document()
    style = document.styles["Normal"]
    style.font.size = Pt(10)

    document.add_paragraph(PARAGRAPH_TITLE)
    document.add_paragraph(PARAGRAPH_BODY)
    document.add_paragraph(PARAGRAPH_TABLE_1)

    table = document.add_table(rows=len(TABLE_1_ROWS), cols=4)
    for row_index, row in enumerate(TABLE_1_ROWS):
        for col_index, value in enumerate(row):
            table.cell(row_index, col_index).text = value

    document.add_paragraph(PARAGRAPH_TABLE_2)
    table = document.add_table(rows=1 + len(TABLE_2_PAGE_1) + len(TABLE_2_PAGE_2), cols=4)
    all_rows = [TABLE_2_HEADER, *TABLE_2_PAGE_1, *TABLE_2_PAGE_2]
    for row_index, row in enumerate(all_rows):
        for col_index, value in enumerate(row):
            table.cell(row_index, col_index).text = value

    for line in XML_REQUEST_LINES:
        document.add_paragraph(line)
    document.add_paragraph(PARAGRAPH_RESPONSE)
    document.add_paragraph(XML_RESPONSE_LINE)

    table = document.add_table(rows=len(TABLE_3_ROWS), cols=3)
    for row_index, row in enumerate(TABLE_3_ROWS):
        for col_index, value in enumerate(row):
            table.cell(row_index, col_index).text = value

    document.save(path)


def build_image_table_pdf(path: Path) -> None:
    """文本页 + 图片化表格页：探测应放行，校验器应单独报告图片表格。"""
    document = fitz.open()
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    for index in range(12):
        _insert(
            page,
            MARGIN_X,
            90 + index * 16,
            f"Paragraph {index + 1}: request field description with enough text.",
            size=10,
        )

    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    grid = fitz.Rect(MARGIN_X, 120, MARGIN_X + 300, 260)
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 300, 140), False)
    pixmap.clear_with(220)
    page.insert_image(grid, pixmap=pixmap)
    for index in range(4):
        y = grid.y0 + index * ((grid.height) / 3)
        page.draw_line((grid.x0, y), (grid.x1, y), width=0.8)
    for index in range(3):
        x = grid.x0 + index * (grid.width / 2)
        page.draw_line((x, grid.y0), (x, grid.y1), width=0.8)
    page.draw_line((grid.x0, grid.y1), (grid.x1, grid.y1), width=0.8)
    page.draw_line((grid.x1, grid.y0), (grid.x1, grid.y1), width=0.8)

    document.save(path)
    document.close()


def build_encrypted_pdf(path: Path) -> None:
    document = fitz.open()
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _insert(page, MARGIN_X, 90, "Encrypted document body.", size=11)
    document.save(
        path,
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner-secret",
        user_pw="user-secret",
    )
    document.close()


REPAIR_JSON_LINES = ["{", '"code": "00",', '"result": null,', '"message": "ok",', "}"]
REPAIR_LOST_LINE = "Continuation text after the table is missing."


def build_repair_fixture_pdf(path: Path) -> None:
    """补偿用例的 PDF：跨页表（表头在页底、表体在下一页页首）+ JSON 代码块 + 表后续文。"""
    document = fitz.open()
    widths = [110.0, 90.0, 80.0, 80.0]

    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _insert(page, MARGIN_X, 95, "2.1 Transaction request fields", size=12)
    _insert(page, MARGIN_X, 120, PARAGRAPH_TABLE_1, size=10)
    _draw_table(page, MARGIN_X, 160, widths, TABLE_1_ROWS)
    _insert(page, MARGIN_X, 380, "3.1 Request sample", size=12)
    for offset, line in enumerate(REPAIR_JSON_LINES):
        _insert(page, MARGIN_X, 400 + offset * 14, line, size=9)
    _insert(page, MARGIN_X, 500, PARAGRAPH_TABLE_2, size=10)
    _insert(page, MARGIN_X, 520, REPAIR_LOST_LINE, size=10)
    # 表头单独留在页底，表体整块落到下一页页首。
    _draw_table(page, MARGIN_X, 690, widths, [TABLE_2_HEADER])

    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _draw_table(page, MARGIN_X, 80, widths, [TABLE_2_HEADER, *TABLE_2_PAGE_2])
    _insert(page, MARGIN_X, 200, "Response example shows the result status.", size=10)

    document.save(path)
    document.close()


def build_degraded_docx(path: Path) -> None:
    """模拟 pdf2docx 的确定性丢失：表体缺失、空 1x1 代码块、续文丢失、标题伪表。"""
    document = Document()
    heading = document.add_table(rows=1, cols=2)
    heading.cell(0, 0).text = "2.1"
    heading.cell(0, 1).text = "Transaction request fields"

    document.add_paragraph(PARAGRAPH_TABLE_1)
    table = document.add_table(rows=2, cols=4)
    for row_index, row in enumerate(TABLE_1_ROWS[:2]):
        for col_index, value in enumerate(row):
            table.cell(row_index, col_index).text = value

    document.add_paragraph("3.1 Request sample")
    document.add_table(rows=1, cols=1)
    document.add_paragraph(PARAGRAPH_TABLE_2)
    table = document.add_table(rows=1, cols=4)
    for col_index, value in enumerate(TABLE_2_HEADER):
        table.cell(0, col_index).text = value
    document.add_paragraph("Response example shows the result status.")

    document.save(path)


class PdfFixtureMetricsTests(unittest.TestCase):
    """合成 docx/PDF 对上的真实指标（同时打印实测值，便于评估是否补偿）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temp.name)
        cls.pdf_path = cls.root / "interface.pdf"
        cls.truth_docx = cls.root / "ground-truth.docx"
        build_fixture_pdf(cls.pdf_path)
        build_ground_truth_docx(cls.truth_docx)
        cls.cache_root = cls.root / "cache"
        cls.converted = convert_pdf_to_docx(cls.pdf_path, cache_root=cls.cache_root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temp.cleanup()

    def test_probe_accepts_text_pdf(self) -> None:
        probe = pdf_probe.probe_pdf(self.pdf_path)
        self.assertTrue(probe.ok, probe.rejection_message)
        self.assertEqual(2, probe.pages)

    def test_conversion_produces_docx_and_manifest(self) -> None:
        self.assertTrue(self.converted.path.is_file())
        manifest = json.loads(
            (self.converted.cache_dir / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            pdf_conversion._sha256_file(self.pdf_path), manifest["sourceSha256"]
        )
        self.assertEqual(self.converted.source_sha256, manifest["sourceSha256"])
        self.assertEqual(
            manifest["docxSha256"],
            pdf_conversion._sha256_file(self.converted.path),
        )

    def test_metrics_against_ground_truth_docx(self) -> None:
        report = verify_pdf_against_docx(self.pdf_path, self.truth_docx)
        metrics = report.metrics
        print("[pdf-vs-truth]", json.dumps(metrics, ensure_ascii=False))
        self.assertGreaterEqual(metrics["textCoverageGlobal"], 0.98)
        self.assertGreaterEqual(metrics["textCoverageMinPage"], 0.90)
        self.assertGreaterEqual(metrics["tableRecall"], 0.95)
        self.assertGreaterEqual(metrics["tablePrecision"], 0.90)
        self.assertGreaterEqual(metrics["cellHitRate"], 0.95)
        self.assertEqual(1.0, metrics["xmlRecall"])
        self.assertGreaterEqual(metrics["xmlElementF1"], 0.95)
        self.assertNotEqual("fail", report.verdict, report.summary_message())
        self.assertEqual(0, report.metrics["missingRunChars"])

    def test_metrics_against_pdf2docx_output(self) -> None:
        output = self.root / "converted-report" / "completeness.json"
        report = verify_pdf_against_docx(
            self.pdf_path, self.converted.path, output_path=output
        )
        metrics = report.metrics
        print("[pdf-vs-pdf2docx]", json.dumps(metrics, ensure_ascii=False))
        self.assertTrue(output.is_file())
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report.verdict, payload["verdict"])
        self.assertIn("tableRecall", payload["metrics"])
        self.assertGreaterEqual(metrics["textCoverageGlobal"], 0.98)
        self.assertGreaterEqual(metrics["textCoverageMinPage"], 0.90)
        self.assertGreaterEqual(metrics["tableRecall"], 0.95)
        self.assertGreaterEqual(metrics["tablePrecision"], 0.90)
        self.assertGreaterEqual(metrics["cellHitRate"], 0.95)
        self.assertEqual(1.0, metrics["xmlRecall"])
        self.assertGreaterEqual(metrics["xmlElementF1"], 0.95)
        self.assertNotEqual("fail", report.verdict, report.summary_message())

    def test_cross_page_table_is_merged(self) -> None:
        report = verify_pdf_against_docx(self.pdf_path, self.converted.path)
        # 跨页表应合并为一张逻辑表：3 张 PDF 表 + 3 张 docx 表。
        self.assertEqual(3, report.table_detail["pdfCount"])
        self.assertEqual(3, report.table_detail["docxCount"])
        table_2 = [
            item
            for item in report.table_detail.get("unmatchedPdf", [])
            if item["page"] == 1
        ]
        self.assertEqual([], table_2)

    def test_failure_messages_use_one_decimal_and_raw_comparison(self) -> None:
        degraded = self.root / "degraded.docx"
        document = Document(str(self.truth_docx))
        for paragraph in list(document.paragraphs):
            if paragraph.text == PARAGRAPH_BODY:
                paragraph._element.getparent().remove(paragraph._element)
                break
        last_table = document.tables[-1]
        last_table._element.getparent().remove(last_table._element)
        document.save(str(degraded))

        report = verify_pdf_against_docx(self.pdf_path, degraded)
        self.assertEqual("fail", report.verdict)
        details = {issue["code"]: issue.get("detail", "") for issue in report.issues}
        self.assertIn("共 1 处片段", details["PDF_TEXT_RUN_MISSING"])
        self.assertIn("起始第 1 页", details["PDF_TEXT_RUN_MISSING"])
        # 3 张 PDF 表丢失 1 张 -> 66.7%，展示一位小数，且与阈值文本一致。
        self.assertIn("表格召回 66.7%（阈值 95.0%）", details["PDF_TABLE_MISSING"])
        summary = report.summary_message()
        self.assertIn("共 1 处片段", summary)
        self.assertNotIn("95%（阈值 95%）", summary)


class PdfWorkerEncodingTests(unittest.TestCase):
    def test_worker_error_is_decoded_as_utf8(self) -> None:
        """中文 Windows 上不得用 GBK 解码 worker 输出，否则中文错误信息被吞。"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "不存在中文.pdf"
            output = root / "converted.docx"
            with self.assertRaises(PdfConversionError) as raised:
                pdf_conversion._run_worker(missing, output, 10)
            self.assertIn("不存在中文", raised.exception.message)



class DocxToPdfRoundtripTests(unittest.TestCase):
    """有 LibreOffice 时走真实的 docx→PDF→docx 往返；否则跳过。"""

    def test_docx_to_pdf_roundtrip_metrics(self) -> None:
        from webapp.doc_conversion import find_libreoffice

        office = find_libreoffice()
        if office is None:
            self.skipTest("未安装 LibreOffice/soffice，跳过 docx→PDF 真实往返")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docx_path = root / "source.docx"
            build_ground_truth_docx(docx_path)
            completed = subprocess.run(
                [
                    str(office),
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(root),
                    str(docx_path),
                ],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            self.assertEqual(0, completed.returncode, completed.stderr)
            pdf_path = root / "source.pdf"
            self.assertTrue(pdf_path.is_file())

            converted = convert_pdf_to_docx(pdf_path, cache_root=root / "cache")
            report = verify_pdf_against_docx(pdf_path, converted.path)
            print("[docx-pdf-roundtrip]", json.dumps(report.metrics, ensure_ascii=False))
            self.assertNotEqual("fail", report.verdict, report.summary_message())
            self.assertGreaterEqual(report.metrics["textCoverageGlobal"], 0.98)
            self.assertGreaterEqual(report.metrics["tableRecall"], 0.95)


class PdfImageTableTests(unittest.TestCase):
    def test_image_table_is_reported_not_silently_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf_path = root / "image-table.pdf"
            build_image_table_pdf(pdf_path)
            truth = root / "ground-truth.docx"
            build_ground_truth_docx(truth)

            probe = pdf_probe.probe_pdf(pdf_path)
            self.assertTrue(probe.ok, probe.rejection_message)

            report = verify_pdf_against_docx(pdf_path, truth)
            codes = {issue["code"] for issue in report.issues}
            self.assertIn("PDF_IMAGE_TABLE", codes)
            self.assertEqual(1, len(report.table_detail["imageTables"]))
            self.assertEqual(2, report.table_detail["imageTables"][0]["page"])


class PdfProbeTests(unittest.TestCase):
    def test_encrypted_pdf_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "encrypted.pdf"
            build_encrypted_pdf(path)
            probe = pdf_probe.probe_pdf(path)
        self.assertFalse(probe.ok)
        self.assertEqual("PDF_ENCRYPTED", probe.rejection_code)

    def test_image_only_pdf_has_no_text_layer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scan.pdf"
            document = fitz.open()
            page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 200), False)
            pixmap.clear_with(180)
            page.insert_image(fitz.Rect(72, 72, 472, 472), pixmap=pixmap)
            document.save(path)
            document.close()
            probe = pdf_probe.probe_pdf(path)
        self.assertFalse(probe.ok)
        self.assertEqual("PDF_NO_TEXT_LAYER", probe.rejection_code)

    def test_too_many_pages_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "many.pdf"
            document = fitz.open()
            for _ in range(201):
                document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            document.save(path)
            document.close()
            probe = pdf_probe.probe_pdf(path)
        self.assertFalse(probe.ok)
        self.assertEqual("PDF_TOO_MANY_PAGES", probe.rejection_code)

    def test_size_limit_is_enforced_before_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "big.pdf"
            build_fixture_pdf(path)
            probe = pdf_probe.probe_pdf(path, max_bytes=10)
        self.assertFalse(probe.ok)
        self.assertEqual("PDF_TOO_LARGE", probe.rejection_code)

    def test_corrupted_pdf_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.pdf"
            path.write_bytes(b"%PDF-1.4 broken content")
            probe = pdf_probe.probe_pdf(path)
        self.assertFalse(probe.ok)
        self.assertEqual("PDF_CORRUPTED", probe.rejection_code)


class PdfConversionTests(unittest.TestCase):
    def test_timeout_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "slow.pdf"
            build_fixture_pdf(path)
            with (
                patch(
                    "webapp.pdf_conversion.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="worker", timeout=180),
                ),
                self.assertRaises(PdfConversionError) as caught,
            ):
                convert_pdf_to_docx(path, cache_root=Path(directory) / "cache")
        self.assertEqual("PDF_CONVERSION_TIMEOUT", caught.exception.code)

    def test_worker_crash_surfaces_worker_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "crash.pdf"
            build_fixture_pdf(path)
            crashed = type(
                "Result",
                (),
                {
                    "returncode": 1,
                    "stdout": "",
                    "stderr": '{"ok": false, "error": "WorkerCrashed: boom"}',
                },
            )()
            with (
                patch("webapp.pdf_conversion.subprocess.run", return_value=crashed),
                self.assertRaises(PdfConversionError) as caught,
            ):
                convert_pdf_to_docx(path, cache_root=Path(directory) / "cache")
        self.assertEqual("PDF_CONVERSION_FAILED", caught.exception.code)
        self.assertIn("boom", caught.exception.message)

    def test_corrupted_worker_output_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad-output.pdf"
            build_fixture_pdf(path)

            def fake_run(command, **_kwargs):
                Path(command[4]).write_bytes(b"not-a-docx")
                return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            with (
                patch("webapp.pdf_conversion.subprocess.run", side_effect=fake_run),
                self.assertRaises(PdfConversionError) as caught,
            ):
                convert_pdf_to_docx(path, cache_root=Path(directory) / "cache")
        self.assertEqual("PDF_CONVERSION_FAILED", caught.exception.code)

    def test_cache_hit_skips_reconversion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cached.pdf"
            build_fixture_pdf(path)
            cache_root = Path(directory) / "cache"
            first = convert_pdf_to_docx(path, cache_root=cache_root)
            with patch(
                "webapp.pdf_conversion._run_worker",
                side_effect=AssertionError("不应重复转换"),
            ):
                second = convert_pdf_to_docx(path, cache_root=cache_root)
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)
        self.assertEqual(first.path, second.path)

    def test_concurrent_same_file_is_serialized(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "concurrent.pdf"
            build_fixture_pdf(path)
            cache_root = Path(directory) / "cache"
            results: list = []
            errors: list[BaseException] = []

            def worker() -> None:
                try:
                    results.append(convert_pdf_to_docx(path, cache_root=cache_root))
                except BaseException as error:  # noqa: BLE001 - 测试收集所有失败
                    errors.append(error)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual([], errors)
            self.assertEqual(2, len(results))
            self.assertEqual(results[0].path, results[1].path)
            self.assertTrue(results[0].path.is_file())
            self.assertGreaterEqual(sum(1 for item in results if item.cache_hit), 1)


class PdfEntryFlagTests(unittest.TestCase):
    def test_flag_defaults_to_off(self) -> None:
        from webapp.pdf_entry import pdf_entry_enabled

        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(pdf_entry_enabled())

    def test_convert_doc_to_docx_gates_pdf_when_flag_off(self) -> None:
        from webapp.doc_conversion import convert_doc_to_docx

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "doc.pdf"
            build_fixture_pdf(path)
            with (
                patch.dict("os.environ", {}, clear=True),
                self.assertRaisesRegex(RuntimeError, r"\[PDF_ENTRY_DISABLED\]"),
            ):
                convert_doc_to_docx(path)

    def test_api_rejects_pdf_upload_when_flag_off(self) -> None:
        from webapp.api import create_app

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            client = TestClient(
                create_app(
                    task_database=root / "tasks.sqlite3",
                    distiller_cache_root=root / "cache",
                    demo_snapshot_root=None,
                    load_auth_from_environment=False,
                    validate_llm_configuration=False,
                )
            )
            pdf_bytes = (root / "doc.pdf")
            build_fixture_pdf(pdf_bytes)
            with patch.dict("os.environ", {}, clear=True):
                response = client.post(
                    "/api/agent/start",
                    data={"task_mode": "使用默认骨架生成新工程"},
                    files={"document": ("doc.pdf", pdf_bytes.read_bytes(), "application/pdf")},
                )
        self.assertEqual(415, response.status_code)
        self.assertEqual("PDF_ENTRY_DISABLED", response.json()["detail"]["errorCode"])


class PdfRepairTests(unittest.TestCase):
    """双通道补偿：跨页表体、JSON 代码块、表后续文、伪表扁平化。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temp.name)
        cls.pdf_path = cls.root / "repair.pdf"
        cls.degraded = cls.root / "degraded.docx"
        build_repair_fixture_pdf(cls.pdf_path)
        build_degraded_docx(cls.degraded)
        cls.repaired_path = cls.root / "repaired.docx"
        cls.report_path = cls.root / "repair.json"
        cls.result = repair_pdf_document(
            cls.pdf_path,
            cls.degraded,
            cls.repaired_path,
            report_path=cls.report_path,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temp.cleanup()

    def test_repair_recovers_failed_document(self) -> None:
        before = verify_pdf_against_docx(self.pdf_path, self.degraded)
        after = verify_pdf_against_docx(self.pdf_path, self.result.path)
        self.assertEqual("fail", before.verdict)
        self.assertNotEqual("fail", after.verdict, after.summary_message())
        self.assertEqual(0, after.metrics["missingRunChars"])
        self.assertGreaterEqual(after.metrics["textCoverageGlobal"], 0.98)
        self.assertGreaterEqual(after.metrics["textCoverageMinPage"], 0.90)
        self.assertGreaterEqual(after.metrics["tableRecall"], 0.95)
        self.assertGreaterEqual(after.metrics["tablePrecision"], 0.90)
        self.assertGreaterEqual(after.metrics["cellHitRate"], 0.95)

    def test_repair_actions_are_auditable(self) -> None:
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual("pymupdf", report["channel"])
        applied = report["applied"]
        kinds = {item["kind"] for item in applied}
        self.assertTrue({"table_rows", "code_block", "paragraphs", "flatten_heading"} <= kinds)
        for item in applied:
            self.assertEqual("pymupdf", item["channel"])
            self.assertIn("confidence", item)
            self.assertIn("page", item)
            self.assertEqual(4, len(item["bbox"]))
        code = next(item for item in applied if item["kind"] == "code_block")
        self.assertIn('"result": null', code["content"][0])
        self.assertEqual(1, code["page"])
        self.assertEqual([], report["pendingConfirmations"])
        self.assertEqual([], report["unresolved"])

    def test_repaired_docx_contains_recovered_content(self) -> None:
        document = Document(str(self.result.path))
        tables = document.tables
        self.assertFalse(
            any(len(table.rows) == 1 and len(table.columns) == 2 for table in tables)
        )
        rows = [
            [cell.text for cell in row.cells] for table in tables for row in table.rows
        ]
        self.assertIn(["batchNo", "STRING", "12", "N"], rows)
        self.assertIn(["seqNo", "STRING", "10", "N"], rows)
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        self.assertTrue(any('"result": null' in text for text in paragraphs))
        self.assertIn(REPAIR_LOST_LINE, paragraphs)

    def test_cached_repair_is_reused_only_for_same_source(self) -> None:
        cached = load_cached_repair(self.root, self.degraded)
        self.assertIsNotNone(cached)
        self.assertTrue(cached.cache_hit)
        self.assertTrue(cached.repaired)
        self.assertEqual(self.result.path, cached.path)

        changed = self.root / "changed.docx"
        document = Document(str(self.degraded))
        document.add_paragraph("额外段落")
        document.save(str(changed))
        self.assertIsNone(load_cached_repair(self.root, changed))

    def test_repair_failure_leaves_no_partial_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf_path = root / "repair.pdf"
            degraded = root / "degraded.docx"
            build_repair_fixture_pdf(pdf_path)
            build_degraded_docx(degraded)
            output = root / "repaired.docx"
            report = root / "repair.json"
            with (
                patch(
                    "webapp.pdf_repair._apply_actions",
                    side_effect=RuntimeError("boom"),
                ),
                self.assertRaises(RuntimeError),
            ):
                repair_pdf_document(pdf_path, degraded, output, report_path=report)
            self.assertFalse(output.exists())
            self.assertFalse(report.exists())
            self.assertEqual([], list(root.glob("*.tmp")))


class PdfEntryRepairTests(unittest.TestCase):
    """入口编排：fail -> 补偿 -> 复校；补偿异常回退 422，仍不达标继续 422。"""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.pdf_path = self.root / "repair.pdf"
        build_repair_fixture_pdf(self.pdf_path)
        self.cache_root = self.root / "cache"
        self.cache_dir = self.cache_root / "entry"
        self.cache_dir.mkdir(parents=True)
        self.degraded = self.cache_dir / "converted.docx"
        build_degraded_docx(self.degraded)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _conversion(self):
        from webapp.pdf_conversion import ConversionResult

        return ConversionResult(
            path=self.degraded,
            cache_dir=self.cache_dir,
            source_sha256="a" * 64,
            pages=2,
            cache_hit=False,
            manifest={},
        )

    def _prepare(self):
        from webapp.pdf_entry import prepare_pdf_document

        return prepare_pdf_document(self.pdf_path, cache_root=self.cache_root)

    def test_entry_repairs_failed_verdict_and_accepts(self) -> None:
        with (
            patch.dict("os.environ", {"DOCUMENT_PDF_ENTRY": "1"}),
            patch(
                "webapp.pdf_conversion.convert_pdf_to_docx",
                return_value=self._conversion(),
            ),
        ):
            prepared = self._prepare()

        self.assertEqual("repaired.docx", prepared.document_path.name)
        self.assertTrue(prepared.document_path.is_file())
        self.assertNotEqual("fail", prepared.completeness["verdict"])
        self.assertTrue(prepared.repair.get("summary"))
        before = json.loads(
            (self.cache_dir / "completeness.before.json").read_text(encoding="utf-8")
        )
        after = json.loads(
            (self.cache_dir / "completeness.json").read_text(encoding="utf-8")
        )
        self.assertEqual("fail", before["verdict"])
        self.assertNotEqual("fail", after["verdict"])

    def test_entry_rejects_when_repair_crashes(self) -> None:
        from webapp.pdf_entry import PdfEntryRejected

        with (
            patch.dict("os.environ", {"DOCUMENT_PDF_ENTRY": "1"}),
            patch(
                "webapp.pdf_conversion.convert_pdf_to_docx",
                return_value=self._conversion(),
            ),
            patch(
                "webapp.pdf_repair.repair_pdf_document",
                side_effect=RuntimeError("boom"),
            ),
            self.assertRaises(PdfEntryRejected) as raised,
        ):
            self._prepare()
        self.assertEqual("PDF_REPAIR_FAILED", raised.exception.code)
        self.assertEqual(422, raised.exception.status_code)
        self.assertFalse((self.cache_dir / "repaired.docx").exists())
        self.assertFalse((self.cache_dir / "repair.json").exists())

    def test_entry_keeps_rejection_when_repair_is_insufficient(self) -> None:
        from webapp.pdf_entry import PdfEntryRejected
        from webapp.pdf_repair import RepairResult

        before = verify_pdf_against_docx(self.pdf_path, self.degraded)
        self.assertEqual("fail", before.verdict)
        fake = RepairResult(
            path=self.degraded,
            repaired=True,
            cache_hit=False,
            duration_ms=1.0,
            report={"summary": {}, "pendingConfirmations": [], "unresolved": []},
        )
        with (
            patch.dict("os.environ", {"DOCUMENT_PDF_ENTRY": "1"}),
            patch(
                "webapp.pdf_conversion.convert_pdf_to_docx",
                return_value=self._conversion(),
            ),
            patch("webapp.pdf_repair.repair_pdf_document", return_value=fake),
            patch(
                "webapp.pdf_completeness.verify_pdf_against_docx",
                return_value=before,
            ),
            self.assertRaises(PdfEntryRejected) as raised,
        ):
            self._prepare()
        self.assertEqual(before.primary_error_code(), raised.exception.code)
        self.assertIn("第 1 页", raised.exception.message)


class PdfHardBlockTests(unittest.TestCase):
    def setUp(self) -> None:
        from webapp.api import UPLOAD_ROOT, create_app

        self.upload_root = UPLOAD_ROOT
        self.upload_root.mkdir(parents=True, exist_ok=True)
        self.before_uploads = {path for path in self.upload_root.iterdir()}
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.client = TestClient(
            create_app(
                task_database=root / "tasks.sqlite3",
                distiller_cache_root=root / "cache",
                demo_snapshot_root=None,
                load_auth_from_environment=False,
                validate_llm_configuration=False,
            )
        )
        self.pdf_bytes_path = root / "doc.pdf"
        build_fixture_pdf(self.pdf_bytes_path)
        self.pdf_bytes = self.pdf_bytes_path.read_bytes()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()
        for leftover in set(self.upload_root.iterdir()) - self.before_uploads:
            shutil.rmtree(leftover, ignore_errors=True)

    def _post_pdf(self):
        return self.client.post(
            "/api/agent/start",
            data={"task_mode": "使用默认骨架生成新工程"},
            files={"document": ("doc.pdf", self.pdf_bytes, "application/pdf")},
        )

    def test_failed_check_returns_422_and_cleans_upload_dir(self) -> None:
        from webapp.pdf_entry import PdfEntryRejected

        before = {path for path in self.upload_root.iterdir()}
        with (
            patch("webapp.api.pdf_entry_enabled", return_value=True),
            patch("webapp.api.load_project_env"),
            patch(
                "webapp.api.prepare_pdf_document",
                side_effect=PdfEntryRejected(
                    "PDF_TEXT_INCOMPLETE",
                    "PDF 内容完整性校验未通过：文本覆盖率 61.0%。",
                ),
            ),
        ):
            response = self._post_pdf()
        after = {path for path in self.upload_root.iterdir()}
        self.assertEqual(422, response.status_code)
        self.assertEqual("PDF_TEXT_INCOMPLETE", response.json()["detail"]["errorCode"])
        self.assertIn("文本覆盖率", response.json()["detail"]["message"])
        self.assertEqual(set(), after - before)

    def test_passing_check_uses_converted_document_and_source_sha(self) -> None:
        import copy

        from webapp.pdf_entry import PreparedPdfDocument

        artifact = {
            "partialIr": {
                "irVersion": "1.0.0",
                "transactions": [
                    {
                        "transactionCode": "TX_A",
                        "transactionName": "示例查询",
                        "entryType": "HTTP",
                    }
                ],
                "fieldTables": [],
                "codeTables": [],
                "cryptography": {"globalSwitchReference": None, "policies": []},
                "communications": [],
            },
            "pendingConfirmations": [],
            "consistencyFindings": [],
            "semanticConsistencyAudit": {},
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)
            run_dir = Path(self.temp_dir.name)

        converted = Path(self.temp_dir.name) / "converted.docx"
        build_ground_truth_docx(converted)
        prepared = PreparedPdfDocument(
            source_path=self.pdf_bytes_path,
            source_sha256="a" * 64,
            document_path=converted,
            cache_dir=Path(self.temp_dir.name),
            cache_hit=False,
            probe={},
            completeness={},
        )
        with (
            patch("webapp.api.pdf_entry_enabled", return_value=True),
            patch("webapp.api.load_project_env"),
            patch("webapp.api.prepare_pdf_document", return_value=prepared),
            patch(
                "webapp.api.start_agent_workflow_session", return_value=Session()
            ) as start,
        ):
            response = self._post_pdf()
        self.assertEqual(200, response.status_code)
        self.assertEqual(converted, Path(start.call_args.args[0]).resolve())
        self.assertEqual(200, response.status_code)


class ExtractorSourceShaTests(unittest.TestCase):
    def test_manifest_source_sha_is_preferred(self) -> None:
        from ir_pipeline.extractor import _document_source_sha256

        with tempfile.TemporaryDirectory() as directory:
            cache_dir = Path(directory) / "abcdef"
            cache_dir.mkdir()
            docx_path = cache_dir / "converted.docx"
            build_ground_truth_docx(docx_path)
            manifest = {"sourceSha256": "b" * 64}
            (cache_dir / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            self.assertEqual("b" * 64, _document_source_sha256(docx_path))

    def test_plain_docx_hashes_the_file(self) -> None:
        from ir_pipeline.extractor import _document_source_sha256

        with tempfile.TemporaryDirectory() as directory:
            docx_path = Path(directory) / "plain.docx"
            build_ground_truth_docx(docx_path)
            expected = pdf_conversion._sha256_file(docx_path)
            self.assertEqual(expected, _document_source_sha256(docx_path))


class DocxRegressionTests(unittest.TestCase):
    def test_docx_upload_still_goes_through_docx_path(self) -> None:
        import copy

        from webapp.api import create_app

        artifact = {
            "partialIr": {
                "irVersion": "1.0.0",
                "transactions": [
                    {
                        "transactionCode": "TX_A",
                        "transactionName": "示例查询",
                        "entryType": "HTTP",
                    }
                ],
                "fieldTables": [],
                "codeTables": [],
                "cryptography": {"globalSwitchReference": None, "policies": []},
                "communications": [],
            },
            "pendingConfirmations": [],
            "consistencyFindings": [],
            "semanticConsistencyAudit": {},
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)
            run_dir = Path(tempfile.mkdtemp())

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docx_path = root / "interface.docx"
            build_ground_truth_docx(docx_path)
            client = TestClient(
                create_app(
                    task_database=root / "tasks.sqlite3",
                    distiller_cache_root=root / "cache",
                    demo_snapshot_root=None,
                    load_auth_from_environment=False,
                    validate_llm_configuration=False,
                )
            )
            with (
                patch("webapp.api.pdf_entry_enabled", return_value=True),
                patch("webapp.api.load_project_env"),
                patch("webapp.api.prepare_pdf_document") as prepare,
                patch(
                    "webapp.api.start_agent_workflow_session", return_value=Session()
                ),
            ):
                response = client.post(
                    "/api/agent/start",
                    data={"task_mode": "使用默认骨架生成新工程"},
                    files={
                        "document": (
                            "interface.docx",
                            docx_path.read_bytes(),
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        )
                    },
                )
        self.assertEqual(200, response.status_code)
        prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
