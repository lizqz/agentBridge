from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from docx import Document

from ir_pipeline.document import REDACTED, load_document_evidence
from webapp.confirmation_evidence import (
    MAX_EXCERPTS_PER_FIELD,
    NO_EVIDENCE_TEXT,
    ConfirmationEvidenceContext,
    EvidenceBlock,
    EvidenceExcerpt,
    build_confirmation_evidence,
    render_confirmation_evidence_group,
    unique_explicit_evidence_value,
)
from webapp.guided_confirmation import GUIDED_FIELD_SPECS

ROOT = Path(__file__).resolve().parents[1]
REAL_DOCX = ROOT / "公积金冲还商业贷款接口文档(4).docx"
REAL_ARTIFACT = (
    ROOT
    / "generated"
    / "web-runs"
    / "809a67fd7ddc4a148cb11b4ca8e38699"
    / "node1-extraction.json"
)


def _source_by_location(path: Path) -> dict[str, str]:
    evidence = load_document_evidence(path)
    result = {
        str(item["sourceLocation"]): str(item["text"])
        for item in evidence.fragments
    }
    for table_position, table in enumerate(evidence.tables, start=1):
        raw_index = table.get("index")
        table_index = raw_index + 1 if isinstance(raw_index, int) else table_position
        for row_index, row in enumerate(table.get("rows", []), start=1):
            text = " | ".join(str(cell).strip() for cell in row if str(cell).strip())
            result[f"DOCX 表格 {table_index} 第 {row_index} 行"] = text
    return result


class ConfirmationEvidenceTests(unittest.TestCase):
    def test_unique_explicit_value_accepts_one_supported_value(self) -> None:
        excerpt = EvidenceExcerpt("DOCX 段落 10", "SM4 采用 ECB 分组模式。")
        block = EvidenceBlock("cryptography", "mode", (excerpt,))

        result = unique_explicit_evidence_value(
            block,
            {"ECB": (r"ECB",), "CBC": (r"CBC",), "GCM": (r"GCM",)},
        )

        self.assertEqual(("ECB", excerpt), result)

    def test_unique_explicit_value_accepts_repeated_excerpts_for_same_value(self) -> None:
        first = EvidenceExcerpt("DOCX 段落 10", "加密方法使用 ECB。")
        second = EvidenceExcerpt("DOCX 表格 15 第 1 行", "SM4Utils.encryptEcb(data, key)")
        block = EvidenceBlock("cryptography", "mode", (first, second))

        result = unique_explicit_evidence_value(
            block,
            {"ECB": (r"ECB",), "CBC": (r"CBC",), "GCM": (r"GCM",)},
        )

        self.assertEqual(("ECB", first), result)

    def test_unique_explicit_value_rejects_conflicting_values(self) -> None:
        block = EvidenceBlock(
            "cryptography",
            "mode",
            (
                EvidenceExcerpt("DOCX 段落 10", "旧系统使用 ECB。"),
                EvidenceExcerpt("DOCX 段落 11", "新接口支持 CBC。"),
            ),
        )

        result = unique_explicit_evidence_value(
            block,
            {"ECB": (r"ECB",), "CBC": (r"CBC",), "GCM": (r"GCM",)},
        )

        self.assertIsNone(result)

    def test_real_document_covers_every_guided_field_with_grounded_blocks(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        evidence_map = build_confirmation_evidence(
            REAL_DOCX,
            artifact["partialIr"],
            artifact["pendingConfirmations"],
        )
        source = _source_by_location(REAL_DOCX)

        self.assertEqual(set(GUIDED_FIELD_SPECS), set(evidence_map))
        for group, specs in GUIDED_FIELD_SPECS.items():
            with self.subTest(group=group):
                self.assertEqual(set(specs), set(evidence_map[group]))
            for field_key, block in evidence_map[group].items():
                with self.subTest(group=group, field=field_key):
                    self.assertIsInstance(block, EvidenceBlock)
                    self.assertEqual(group, block.group)
                    self.assertEqual(field_key, block.field_key)
                    self.assertLessEqual(
                        len(block.excerpts), MAX_EXCERPTS_PER_FIELD
                    )
                    if block.found:
                        self.assertTrue(block.location)
                        self.assertTrue(block.quote)
                        for excerpt in block.excerpts:
                            self.assertIn(excerpt.location, source)
                            self.assertIn(excerpt.quote, source[excerpt.location])
                        self.assertEqual("", block.message)
                    else:
                        self.assertEqual("", block.location)
                        self.assertEqual("", block.quote)
                        self.assertEqual(NO_EVIDENCE_TEXT, block.message)

    def test_real_document_shows_specific_related_but_insufficient_clues(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        evidence_map = build_confirmation_evidence(
            REAL_DOCX,
            artifact["partialIr"],
            artifact["pendingConfirmations"],
        )

        message_format = evidence_map["communications"]["messageFormat"]
        self.assertTrue(message_format.found)
        self.assertEqual("DOCX 段落 69", message_format.location)
        self.assertIn("接口参数统一采用json格式", message_format.quote)

        mode = evidence_map["cryptography"]["mode"]
        self.assertTrue(mode.found)
        self.assertTrue(
            any("SM4Utils.encryptEcb" in item.quote for item in mode.excerpts)
        )
        self.assertTrue(
            any(item.location == "DOCX 表格 15 第 1 行" for item in mode.excerpts)
        )

        entry_type = evidence_map["transactions"]["entryType"]
        self.assertTrue(entry_type.found)
        self.assertTrue(any("专线网络" in item.quote for item in entry_type.excerpts))
        self.assertNotIn("HTTP", " ".join(item.quote for item in entry_type.excerpts))
        self.assertNotIn("SOCKET", " ".join(item.quote for item in entry_type.excerpts))

    def test_specific_matchers_reject_attachment_base64_and_bank_code_wording(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confirmation-evidence-") as raw_dir:
            path = Path(raw_dir) / "semantic-boundaries.docx"
            document = Document()
            document.add_paragraph("接口参数统一采用 JSON 格式。")
            document.add_paragraph("加密后的密文使用 HEX 字符串传输。")
            document.add_paragraph("银行编码表")
            table = document.add_table(rows=1, cols=2)
            table.rows[0].cells[0].text = "SQXY"
            table.rows[0].cells[1].text = "申请协议文件为PDF文件的Base64码"
            document.save(path)

            evidence_map = build_confirmation_evidence(path)

        ciphertext = evidence_map["cryptography"]["ciphertextEncoding"]
        self.assertTrue(ciphertext.found)
        joined_ciphertext = "\n".join(item.quote for item in ciphertext.excerpts)
        self.assertIn("密文使用 HEX", joined_ciphertext)
        self.assertNotIn("申请协议文件", joined_ciphertext)
        self.assertNotIn("Base64码", joined_ciphertext)

        charset = evidence_map["communications"]["characterEncoding"]
        self.assertFalse(charset.found)
        self.assertEqual(NO_EVIDENCE_TEXT, charset.message)

    def test_real_document_separates_key_roles_and_retains_weak_protocol_clues(
        self,
    ) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        evidence_map = build_confirmation_evidence(
            REAL_DOCX,
            artifact["partialIr"],
            artifact["pendingConfirmations"],
        )

        cryptography = evidence_map["cryptography"]
        self.assertTrue(cryptography["peerPublicKeyName"].found)
        self.assertTrue(cryptography["selfPrivateKeyName"].found)
        self.assertFalse(cryptography["staticSymmetricKeyName"].found)

        communications = evidence_map["communications"]
        for field_key in ("routingStrategy", "transactionCodeField"):
            with self.subTest(field=field_key):
                block = communications[field_key]
                self.assertTrue(block.found)
                self.assertTrue(
                    any(
                        "JYDM" in excerpt.quote and "交易代码" in excerpt.quote
                        for excerpt in block.excerpts
                    )
                )
        endpoint = communications["endpointTemplate"]
        self.assertTrue(endpoint.found)
        self.assertEqual("DOCX 段落 67", endpoint.location)
        self.assertIn("生产和测试地址待定", endpoint.quote)

    def test_field_context_limits_every_excerpt_to_the_selected_source_row(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        context = ConfirmationEvidenceContext(
            transaction_code="ZJSZ002",
            direction="REQUEST",
            field_name="YWSQBH",
        )

        blocks = build_confirmation_evidence(
            REAL_DOCX,
            artifact["partialIr"],
            context=context,
        )["fieldTables"]

        for field_key in (
            "fieldName",
            "description",
            "documentType",
            "targetType",
            "required",
            "length",
            "note",
            "formatHint",
        ):
            with self.subTest(field=field_key):
                self.assertTrue(blocks[field_key].found)
                self.assertTrue(
                    all(
                        excerpt.location == "DOCX 表格 5 第 10 行"
                        and "YWSQBH" in excerpt.quote
                        for excerpt in blocks[field_key].excerpts
                    )
                )
                self.assertNotIn(
                    "SM4Utils",
                    "\n".join(
                        excerpt.quote for excerpt in blocks[field_key].excerpts
                    ),
                )

    def test_code_table_context_excludes_other_tables_and_java_example(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        context = ConfirmationEvidenceContext(code_set_id="SOURCE_5_1")

        blocks = build_confirmation_evidence(
            REAL_DOCX,
            artifact["partialIr"],
            context=context,
        )["codeTables"]

        self.assertEqual("DOCX 段落 188", blocks["selectedTable"].location)
        self.assertIn("5.1证件类型表", blocks["selectedTable"].quote)
        self.assertTrue(blocks["values"].found)
        self.assertTrue(
            all(
                excerpt.location.startswith("DOCX 表格 11 ")
                for excerpt in blocks["values"].excerpts
            )
        )
        rendered = "\n".join(
            excerpt.quote
            for block in blocks.values()
            for excerpt in block.excerpts
        )
        self.assertNotIn("SM4Utils", rendered)
        self.assertNotIn("DOCX 表格 12", rendered)

    def test_static_key_evidence_requires_static_symmetric_wording(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confirmation-evidence-key-") as raw_dir:
            path = Path(raw_dir) / "key-roles.md"
            path.write_text(
                "每次请求生成临时秘钥，并使用公钥加密。\n"
                "另一类交易使用固定 SM4 对称密钥。\n",
                encoding="utf-8",
            )
            evidence_map = build_confirmation_evidence(path)

        static_key = evidence_map["cryptography"]["staticSymmetricKeyName"]
        self.assertTrue(static_key.found)
        self.assertTrue(all("固定 SM4" in item.quote for item in static_key.excerpts))
        self.assertTrue(
            all("临时" not in item.quote and "公钥" not in item.quote for item in static_key.excerpts)
        )

    def test_missing_evidence_uses_fixed_text_and_pending_reason_is_not_a_quote(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confirmation-evidence-empty-") as raw_dir:
            path = Path(raw_dir) / "unrelated.md"
            path.write_text("本页只介绍业务办理条件。\n", encoding="utf-8")
            evidence_map = build_confirmation_evidence(
                path,
                pending=[
                    {
                        "taskId": "communications",
                        "reason": "AI 看到了 HTTP 线索但证据不足",
                    }
                ],
            )

        for group, blocks in evidence_map.items():
            for field_key, block in blocks.items():
                with self.subTest(group=group, field=field_key):
                    self.assertFalse(block.found)
                    self.assertEqual(NO_EVIDENCE_TEXT, block.message)
                    self.assertNotIn("HTTP", block.quote)

        rendered = render_confirmation_evidence_group("communications", evidence_map)
        self.assertIn(NO_EVIDENCE_TEXT, rendered)
        self.assertNotIn("AI 看到了 HTTP", rendered)

    def test_quotes_only_use_redacted_document_evidence(self) -> None:
        secret = "private-value-that-must-not-be-rendered"
        with tempfile.TemporaryDirectory(prefix="confirmation-evidence-redaction-") as raw_dir:
            path = Path(raw_dir) / "redacted.md"
            path.write_text(
                f"密钥值: {secret}，加密后的密文使用 HEX 编码。\n",
                encoding="utf-8",
            )
            evidence_map = build_confirmation_evidence(path)

        block = evidence_map["cryptography"]["ciphertextEncoding"]
        self.assertTrue(block.found)
        self.assertIn(REDACTED, block.quote)
        self.assertNotIn(secret, block.quote)

    def test_renderer_keeps_document_markdown_inside_preformatted_code(self) -> None:
        with tempfile.TemporaryDirectory(prefix="confirmation-evidence-markdown-") as raw_dir:
            path = Path(raw_dir) / "remote-image.md"
            path.write_text(
                "报文使用 JSON 格式 ![remote](https://example.invalid/pixel.png)\n",
                encoding="utf-8",
            )
            evidence_map = build_confirmation_evidence(path)

        rendered = render_confirmation_evidence_group("communications", evidence_map)
        self.assertIn("<pre><code>", rendered)
        self.assertIn("![remote](https://example.invalid/pixel.png)", rendered)
        self.assertNotIn("> ![remote]", rendered)

    def test_group_renderer_rejects_incomplete_field_mapping(self) -> None:
        evidence_map = build_confirmation_evidence(REAL_DOCX)
        evidence_map["transactions"].pop("entryType")

        with self.assertRaisesRegex(ValueError, "证据字段与引导字段不一致"):
            render_confirmation_evidence_group("transactions", evidence_map)


if __name__ == "__main__":
    unittest.main()
