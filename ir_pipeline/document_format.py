"""Detect the real container format of an uploaded interface document.

The upload endpoint validates suffixes only, so a Word 97-2003 (.doc) or WPS
file renamed to .docx reaches python-docx and fails with ``BadZipFile``. This
module inspects the actual bytes and produces an actionable Chinese message.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

OLE2_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_DOCX_MAIN_PART = "word/document.xml"
_OLE2_STREAM_MARKERS = {
    "encrypted_ooxml": ("EncryptionInfo", "EncryptedPackage"),
    "doc": ("WordDocument",),
}


class DocumentFormatError(ValueError):
    """Raised when a document's real format cannot be processed by the pipeline."""


def _contains_utf16_token(path: Path, token: str) -> bool:
    """Stream-search an OLE2 directory entry name (stored as UTF-16LE)."""
    needle = token.encode("utf-16-le")
    overlap = len(needle) - 1
    tail = b""
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                return False
            buffer = tail + chunk
            if needle in buffer:
                return True
            tail = buffer[-overlap:] if overlap else b""


def sniff_document_format(path: Path) -> str:
    """Return one of: docx, doc, encrypted_ooxml, ole2, rtf, pdf, html, zip,
    corrupt_zip, unknown."""
    resolved = Path(path)
    try:
        with resolved.open("rb") as stream:
            head = stream.read(8)
    except OSError:
        return "unknown"

    if head[:4] in _ZIP_MAGICS:
        if not zipfile.is_zipfile(resolved):
            return "corrupt_zip"
        try:
            with zipfile.ZipFile(resolved) as archive:
                names = set(archive.namelist())
        except (OSError, zipfile.BadZipFile):
            return "corrupt_zip"
        return "docx" if _DOCX_MAIN_PART in names else "zip"

    if head.startswith(OLE2_MAGIC):
        try:
            for kind, markers in _OLE2_STREAM_MARKERS.items():
                if any(_contains_utf16_token(resolved, marker) for marker in markers):
                    return kind
        except OSError:
            return "ole2"
        return "ole2"

    if head.startswith(b"{\\rtf"):
        return "rtf"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"MIME-Version"):
        return "html"
    if head[:1] == b"<":
        return "html"
    return "unknown"


_HINTS = {
    "doc": (
        "该文件实际是 Word 97-2003/WPS .doc 格式（常见于 WPS 另存时选错类型），"
        "请用 WPS/Word 另存为 .docx 后重新上传。"
    ),
    "encrypted_ooxml": "文档已设置打开密码，无法直接解析。请取消密码后另存为 .docx 再上传。",
    "rtf": "文件内容实际是 RTF 格式，请在 Word/WPS 中另存为 .docx 后重新上传。",
    "pdf": "文件内容实际是 PDF，请先转换为 .docx 后重新上传。",
    "html": "文件内容实际是网页/单文件 HTML，请用 Word 打开后另存为 .docx。",
    "zip": "该文件是普通 ZIP 压缩包，不是 Word 文档。",
    "corrupt_zip": "文件后缀是 .docx，但压缩包已损坏或被截断，请重新导出后上传。",
    "ole2": "文件是 OLE2 复合文档，但无法识别为 Word 文档，请另存为 .docx 后重新上传。",
    "unknown": "无法识别文件格式，文件可能已损坏；请另存为 .docx 后重新上传。",
}


def describe_document_format(kind: str) -> str:
    return _HINTS.get(
        kind,
        "文件内容与 .docx 格式不符，请用 Word/WPS 重新另存为 .docx 后上传。",
    )


def ensure_docx(path: Path) -> None:
    """Raise DocumentFormatError when the file is not a real OOXML document."""
    kind = sniff_document_format(path)
    if kind != "docx":
        raise DocumentFormatError(describe_document_format(kind))