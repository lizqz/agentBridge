from __future__ import annotations

import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.datastructures import UploadFile

from ir_pipeline.document_format import (
    DocumentFormatError,
    describe_document_format,
    ensure_docx,
    sniff_document_format,
)
from webapp import api
from webapp.doc_conversion import convert_doc_to_docx

OLE2_HEAD = bytes.fromhex("d0cf11e0a1b11ae1")


def _write(path: Path, payload: bytes) -> Path:
    path.write_bytes(payload)
    return path


def _docx(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    return path


class SniffDocumentFormatTests(unittest.TestCase):
    def test_real_docx(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = _docx(Path(directory) / "a.docx")
            self.assertEqual("docx", sniff_document_format(path))

    def test_word_binary_renamed_to_docx(self) -> None:
        payload = OLE2_HEAD + b"\x00" * 64 + "WordDocument".encode("utf-16-le")
        with tempfile.TemporaryDirectory() as directory:
            path = _write(Path(directory) / "wps.docx", payload)
            self.assertEqual("doc", sniff_document_format(path))
            with self.assertRaises(DocumentFormatError) as caught:
                ensure_docx(path)
            self.assertIn("另存为 .docx", str(caught.exception))

    def test_encrypted_ooxml(self) -> None:
        payload = OLE2_HEAD + b"\x00" * 64 + "EncryptionInfo".encode("utf-16-le")
        with tempfile.TemporaryDirectory() as directory:
            path = _write(Path(directory) / "locked.docx", payload)
            self.assertEqual("encrypted_ooxml", sniff_document_format(path))
            self.assertIn("密码", describe_document_format("encrypted_ooxml"))

    def test_rtf_pdf_html_and_plain_zip(self) -> None:
        cases = {
            "a.rtf": (b"{\\rtf1\\ansi", "rtf"),
            "a.pdf": (b"%PDF-1.7", "pdf"),
            "a.html": (b"<html><body/>", "html"),
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, (payload, expected) in cases.items():
                with self.subTest(name=name):
                    path = _write(Path(directory) / name, payload)
                    self.assertEqual(expected, sniff_document_format(path))
            zip_path = Path(directory) / "plain.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("readme.txt", "hi")
            self.assertEqual("zip", sniff_document_format(zip_path))

    def test_unknown_payload_reports_hint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = _write(Path(directory) / "x.docx", b"\x00\x01\x02\x03" * 4)
            self.assertEqual("unknown", sniff_document_format(path))
            self.assertIn("另存为 .docx", describe_document_format("unknown"))


class UploadValidationTests(unittest.TestCase):
    def test_upload_rejects_wps_doc_disguised_as_docx(self) -> None:
        payload = OLE2_HEAD + b"\x00" * 64 + "WordDocument".encode("utf-16-le")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("webapp.api.UPLOAD_ROOT", Path(directory)),
        ):
            upload = UploadFile(filename="wps.docx", file=BytesIO(payload))
            with self.assertRaises(HTTPException) as caught:
                api._save_upload(upload, api.ALLOWED_DOCUMENT_SUFFIXES)

        self.assertEqual(415, caught.exception.status_code)
        self.assertIn("另存为 .docx", caught.exception.detail["message"])


class ConvertDocTests(unittest.TestCase):
    def test_doc_suffix_with_docx_content_is_reused_without_libreoffice(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            patch(
                "webapp.doc_conversion.find_libreoffice",
                side_effect=AssertionError("内容已是 docx，不应调用 LibreOffice"),
            ),
        ):
            path = _docx(Path(directory) / "a.doc")
            converted = convert_doc_to_docx(path)

            self.assertEqual(".docx", converted.suffix)
            self.assertTrue(converted.is_file())


if __name__ == "__main__":
    unittest.main()