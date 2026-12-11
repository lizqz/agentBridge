from __future__ import annotations

import base64
import importlib.util
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.visual_ocr import (  # noqa: E402
    OfflineTableOCR,
    boxes_to_matrix,
    default_table_ocr,
)
from ir_pipeline.document import load_document_evidence  # noqa: E402

try:
    from docx import Document
except ImportError:  # pragma: no cover - python-docx is a project dependency
    Document = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - Pillow is a project dependency
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]


_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _box(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


class FakeEngine:
    def __init__(self, boxes, texts, scores) -> None:
        self.boxes = boxes
        self.txts = texts
        self.scores = scores

    def __call__(self, _image):
        return SimpleNamespace(boxes=self.boxes, txts=self.txts, scores=self.scores)


class BoxMatrixTests(unittest.TestCase):
    def test_boxes_are_clustered_into_rows_and_columns(self) -> None:
        boxes = [
            _box(10, 10, 60, 40),
            _box(90, 11, 170, 40),
            _box(10, 60, 60, 90),
            _box(90, 59, 170, 90),
        ]
        matrix, confidence = boxes_to_matrix(
            boxes, ["项目", "姓名", "输入", "张三"], [0.9, 0.8, 0.95, 0.85]
        )
        self.assertEqual([["项目", "姓名"], ["输入", "张三"]], matrix)
        self.assertAlmostEqual(0.875, confidence)

    def test_empty_ocr_result_returns_empty_matrix(self) -> None:
        self.assertEqual(([], 0.0), boxes_to_matrix([], [], []))


class OfflineTableOCRTests(unittest.TestCase):
    def test_engine_result_becomes_matrix_and_confidence(self) -> None:
        engine = FakeEngine(
            [_box(10, 10, 60, 40), _box(90, 10, 170, 40)],
            ["字段名称", "数据类型"],
            [0.9, 0.7],
        )
        result = OfflineTableOCR(engine=engine)(_TINY_PNG)
        self.assertEqual("rapidocr", result["engine"])
        self.assertEqual([["字段名称", "数据类型"]], result["rows"])
        self.assertAlmostEqual(0.8, result["confidence"])
        self.assertEqual("", result["error"])

    def test_missing_engine_degrades_without_raising(self) -> None:
        class Broken:
            def __call__(self, _image):
                raise RuntimeError("model missing")

        result = OfflineTableOCR(engine=Broken())(b"not-an-image")
        self.assertEqual([], result["rows"])
        self.assertIn("OCR 识别失败", result["error"])


class VisualPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        if Document is None:
            self.skipTest("python-docx 不可用")

    def test_ocr_rows_recover_a_section_scoped_field_table(self) -> None:
        import base64

        tiny = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        rows = [
            ["项目", "字段名称", "数据类型", "备注"],
            ["输入", "身份证", "string(18)", ""],
        ]
        document = Document()
        document.add_heading("4.1. 查询提取人商业贷款信息", level=2)
        document.add_heading("请求内容", level=3)
        document.add_picture(BytesIO(tiny))

        def ocr(_blob, _meta):
            return {
                "text": "\n".join("\t".join(row) for row in rows),
                "confidence": 0.93,
                "rows": rows,
                "engine": "fake",
                "error": "",
            }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "visual.docx"
            document.save(path)
            evidence = load_document_evidence(path, ocr_callable=ocr)

        table = next(
            item
            for item in evidence.field_tables
            if item.get("transactionCode") == "SECTION_4_1"
        )
        self.assertEqual("request", table["direction"])
        self.assertEqual("4.1. 查询提取人商业贷款信息", table["contextHeading"])
        self.assertEqual("visual", table["channel"])
        self.assertEqual("身份证", table["rows"][0]["字段名称"])


def _chinese_font() -> str | None:
    candidates = [
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
    ]
    return next((str(path) for path in candidates if path.is_file()), None)


_OCR_READY = (
    importlib.util.find_spec("rapidocr") is not None
    and importlib.util.find_spec("onnxruntime") is not None
    and _chinese_font() is not None
    and Image is not None
)


def _render_table(rows: list[list[str]], font_path: str) -> bytes:
    font = ImageFont.truetype(font_path, 24)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8), "white"))
    padding = 8
    widths = [
        max(
            int(probe.textlength(str(row[index]), font=font))
            for row in rows
        )
        + padding * 2
        for index in range(len(rows[0]))
    ]
    row_height = 40
    width = sum(widths)
    height = row_height * len(rows)
    image = Image.new("RGB", (width + 2, height + 2), "white")
    draw = ImageDraw.Draw(image)
    top, left = 1, 1
    for row_index, row in enumerate(rows):
        x = left
        for column, cell in enumerate(row):
            draw.rectangle(
                [x, top + row_index * row_height,
                 x + widths[column], top + (row_index + 1) * row_height],
                outline="black",
            )
            draw.text(
                (x + padding, top + row_index * row_height + padding),
                str(cell),
                fill="black",
                font=font,
            )
            x += widths[column]
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@unittest.skipUnless(_OCR_READY, "本地离线 OCR 或中文字体不可用")
class ImageTableFixtureTests(unittest.TestCase):
    """4.1/4.2 tables rendered as images must survive OCR as field tables."""

    HEADER = ["项目", "字段名称", "数据类型", "备注"]
    TABLES = {
        ("SECTION_4_1", "request"): [
            HEADER,
            ["输入", "身份证", "string(18)", ""],
        ],
        ("SECTION_4_1", "response"): [
            HEADER,
            ["输出", "错误码", "String(2)", "00 表示有记录"],
            ["输出", "错误描述", "String(50)", "错误码为 02 时提供"],
            ["输出", "商贷记录数", "Number(2)", ""],
            ["输出", "贷款唯一识别号", "String(50)", ""],
        ],
        ("SECTION_4_2", "request"): [
            HEADER,
            ["输入", "贷款唯一识别号", "String(50)", ""],
            ["输入", "开始时间", "Date", "yyyyMMdd"],
            ["输入", "结束时间", "Date", "yyyyMMdd"],
        ],
        ("SECTION_4_2", "response"): [
            HEADER,
            ["输出", "贷款唯一识别号", "String(50)", ""],
            ["输出", "商业银行贷款账号", "String(40)", ""],
            ["输出", "贷款金额", "Number(20)", ""],
        ],
    }
    EXPECTED = {
        ("SECTION_4_1", "request"): {"身份证"},
        ("SECTION_4_1", "response"): {"错误码", "错误描述", "商贷记录数", "贷款唯一识别号"},
        ("SECTION_4_2", "request"): {"贷款唯一识别号", "开始时间", "结束时间"},
        ("SECTION_4_2", "response"): {"贷款唯一识别号", "商业银行贷款账号", "贷款金额"},
    }

    def test_image_tables_are_recovered_as_field_tables(self) -> None:
        font = _chinese_font()
        document = Document()
        sections = [
            ("4.1. 查询提取人商业贷款信息", "SECTION_4_1"),
            ("4.2. 单笔按时间段获取还贷数据", "SECTION_4_2"),
        ]
        for heading, code in sections:
            document.add_heading(heading, level=2)
            for direction, label in (("request", "请求内容"), ("response", "应答内容")):
                document.add_heading(label, level=3)
                png = _render_table(self.TABLES[(code, direction)], font)
                document.add_picture(BytesIO(png))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "image-tables.docx"
            document.save(path)
            evidence = load_document_evidence(path, ocr_callable=default_table_ocr)

        recovered = {
            (str(table.get("transactionCode")), str(table.get("direction"))): table
            for table in evidence.field_tables
        }
        for key, expected_names in self.EXPECTED.items():
            self.assertIn(key, recovered, f"未恢复 {key}")
            names = {
                str(row.get("字段名称") or "")
                for row in recovered[key]["rows"]
            }
            self.assertTrue(
                expected_names <= names,
                f"{key} 缺少字段: {expected_names - names}，实际: {names}",
            )


if __name__ == "__main__":
    unittest.main()
