"""Convert legacy .doc uploads to .docx via headless LibreOffice."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def convert_doc_to_docx(doc_path: Path) -> Path:
    """Convert a legacy .doc file to .docx and return the new path.

    Non-.doc paths are returned unchanged. Conversion requires LibreOffice
    (``libreoffice`` or ``soffice`` on PATH); when it is missing the caller
    must surface a clear error so users can convert the file manually.
    """
    resolved = Path(doc_path).resolve()
    if resolved.suffix.lower() != ".doc":
        return resolved
    binary = shutil.which("libreoffice") or shutil.which("soffice")
    if binary is None:
        raise RuntimeError(
            "当前环境未安装 LibreOffice，无法转换 .doc 文件。"
            "请将文档另存为 .docx 格式后重新上传。"
        )
    out_dir = resolved.parent / "converted"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            binary,
            "--headless",
            "--convert-to",
            "docx",
            "--outdir",
            str(out_dir),
            str(resolved),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    detail = (result.stderr or result.stdout or "").strip()
    if result.returncode != 0:
        raise RuntimeError(
            "LibreOffice 转换 .doc 文件失败"
            + (f"：{detail}" if detail else "。")
        )
    out_path = out_dir / f"{resolved.stem}.docx"
    if not out_path.is_file():
        raise RuntimeError(
            f"LibreOffice 转换后未生成 .docx 文件：{out_path}"
            + (f"；{detail}" if detail else "")
        )
    return out_path
