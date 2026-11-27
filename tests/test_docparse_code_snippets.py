from __future__ import annotations

import sys
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.docparse import CodeSnippet, parse_docx  # noqa: E402


def _build_doc_bytes(doc: Document) -> bytes:
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _add_code_style(doc: Document, name: str = "代码"):
    return doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)


class CodeSnippetRecognitionTests(unittest.TestCase):
    """覆盖 design.md §2.2 C-102 全部 7 项场景。"""

    def test_style_named_code_merges_consecutive_paragraphs(self):
        # 场景 1：style 名为 "代码" 的连续段落归并为一个 snippet
        doc = Document()
        style = _add_code_style(doc, "代码")
        doc.add_paragraph("public class Foo {", style=style)
        doc.add_paragraph("int x = 1;", style=style)
        doc.add_paragraph("}", style=style)

        result = parse_docx(_build_doc_bytes(doc))

        self.assertEqual(1, len(result.code_snippets))
        snippet = result.code_snippets[0]
        self.assertEqual("java", snippet.language)
        self.assertIn("public class Foo", snippet.code)
        self.assertIn("int x = 1", snippet.code)
        self.assertIn("}", snippet.code)
        self.assertTrue(snippet.source_location.startswith("uploaded.docx#p"))
        self.assertIn("-p", snippet.source_location)

    def test_monospace_font_paragraph_recognized(self):
        # 场景 2：等宽字体段落识别
        doc = Document()
        paragraph = doc.add_paragraph()
        run = paragraph.add_run("SM4Utils.encrypt(plain);")
        run.font.name = "Consolas"

        result = parse_docx(_build_doc_bytes(doc))

        self.assertEqual(1, len(result.code_snippets))
        self.assertEqual("java", result.code_snippets[0].language)
        self.assertIn("SM4Utils", result.code_snippets[0].code)

    def test_fenced_single_paragraph_stripped(self):
        # 场景 3：fenced ``` 单段落去标记后入 snippet
        doc = Document()
        doc.add_paragraph("```java public class Bar {} ```")

        result = parse_docx(_build_doc_bytes(doc))

        self.assertEqual(1, len(result.code_snippets))
        snippet = result.code_snippets[0]
        self.assertNotIn("```", snippet.code)
        self.assertIn("public class Bar", snippet.code)
        self.assertEqual("java", snippet.language)

    def test_code_heading_followed_by_code_feature_paragraphs(self):
        # 场景 4："示例代码" heading 后的连续代码特征段落归并
        doc = Document()
        doc.add_heading("示例代码", level=1)
        doc.add_paragraph("import cn.hutool.crypto.SmUtil;")
        doc.add_paragraph("String s = SmUtil.sm4Encrypt(key, data);")

        result = parse_docx(_build_doc_bytes(doc))

        self.assertEqual(1, len(result.code_snippets))
        snippet = result.code_snippets[0]
        self.assertEqual("java", snippet.language)
        self.assertEqual("示例代码", snippet.context_heading)
        self.assertIn("import cn.hutool", snippet.code)
        self.assertIn("sm4Encrypt", snippet.code)

    def test_plain_text_not_recognized_as_code(self):
        # 场景 5：非代码段落（普通说明文字）不识别
        doc = Document()
        doc.add_paragraph("这是一段普通的说明文字，用于描述接口的基本信息。")
        doc.add_paragraph("它不包含任何代码特征。")

        result = parse_docx(_build_doc_bytes(doc))

        self.assertEqual(0, len(result.code_snippets))

    def test_language_detection_variants(self):
        # 场景 6：Java / Python / Node / unknown 各一例
        style_name = "Code"
        doc = Document()
        style = _add_code_style(doc, style_name)

        # Java
        doc.add_paragraph("public class A {}", style=style)
        result_java = parse_docx(_build_doc_bytes(doc))
        self.assertEqual("java", result_java.code_snippets[0].language)

        # Python
        doc = Document()
        style = _add_code_style(doc, style_name)
        doc.add_paragraph("def hello():", style=style)
        doc.add_paragraph("import os", style=style)
        result_python = parse_docx(_build_doc_bytes(doc))
        self.assertEqual("python", result_python.code_snippets[0].language)

        # Node
        doc = Document()
        style = _add_code_style(doc, style_name)
        doc.add_paragraph("const fs = require('fs');", style=style)
        doc.add_paragraph("const fn = () => 1;", style=style)
        result_node = parse_docx(_build_doc_bytes(doc))
        self.assertEqual("node", result_node.code_snippets[0].language)

        # unknown
        doc = Document()
        style = _add_code_style(doc, style_name)
        doc.add_paragraph("x = 1", style=style)
        result_unknown = parse_docx(_build_doc_bytes(doc))
        self.assertEqual("unknown", result_unknown.code_snippets[0].language)

    def test_existing_document_parse_result_fields_preserved(self):
        # 场景 7：DocumentParseResult 既有字段不丢
        doc = Document()
        style = _add_code_style(doc, "代码")
        doc.add_paragraph("public class X {}", style=style)

        result = parse_docx(_build_doc_bytes(doc))

        self.assertEqual("uploaded.docx", result.source_name)
        self.assertEqual(0, result.table_count)
        self.assertEqual([], result.tables)
        self.assertEqual([], result.samples)
        self.assertEqual([], result.skipped_table_indices)
        self.assertIsInstance(result.code_snippets, list)
        self.assertEqual(1, len(result.code_snippets))
        self.assertIsInstance(result.code_snippets[0], CodeSnippet)


if __name__ == "__main__":
    unittest.main()