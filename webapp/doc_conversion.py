"""Convert legacy .doc uploads to .docx via headless LibreOffice."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

from ir_pipeline.document_format import describe_document_format, sniff_document_format

LOGGER = logging.getLogger(__name__)

CONVERSION_TIMEOUT_SECONDS = 120
_WINDOWS_INSTALL_HINT = (
    "请安装 LibreOffice（winget install TheDocumentFoundation.LibreOffice），"
    "或设置 LIBREOFFICE_PATH 指向 soffice.exe，"
    "或将文档另存为 .docx 后重新上传。"
)
_UNIX_INSTALL_HINT = (
    "请安装 LibreOffice（例如 apt install libreoffice），"
    "或设置 LIBREOFFICE_PATH 指向 soffice，"
    "或将文档另存为 .docx 后重新上传。"
)


def windows_candidates() -> tuple[Path, ...]:
    """Common LibreOffice install locations on Windows (PATH is often missed)."""
    program_files = os.getenv("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_app_data = os.getenv("LOCALAPPDATA", "")
    candidates = [
        Path(program_files) / "LibreOffice" / "program" / "soffice.exe",
        Path(program_files_x86) / "LibreOffice" / "program" / "soffice.exe",
    ]
    if local_app_data:
        candidates.append(
            Path(local_app_data) / "Programs" / "LibreOffice" / "program" / "soffice.exe"
        )
    for drive in ("C:", "D:", "E:"):
        candidates.append(Path(drive) / "LibreOffice" / "program" / "soffice.exe")
        candidates.append(
            Path(drive) / "Program Files" / "LibreOffice" / "program" / "soffice.exe"
        )
    return tuple(candidates)


def unix_candidates() -> tuple[Path, ...]:
    return (
        Path("/usr/bin/libreoffice"),
        Path("/usr/bin/soffice"),
        Path("/usr/local/bin/libreoffice"),
        Path("/usr/local/bin/soffice"),
        Path("/snap/bin/libreoffice"),
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    )


def libreoffice_candidates() -> tuple[Path, ...]:
    return windows_candidates() if os.name == "nt" else unix_candidates()


def find_libreoffice() -> Path | None:
    """Resolve the LibreOffice binary from env, PATH, then common locations."""
    configured = os.getenv("LIBREOFFICE_PATH", "").strip()
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return path
        LOGGER.warning("LIBREOFFICE_PATH 指向的文件不存在 path=%s", path)
    for name in ("libreoffice", "soffice"):
        binary = shutil.which(name)
        if binary:
            return Path(binary)
    for candidate in libreoffice_candidates():
        if candidate.is_file():
            return candidate
    return None


def _install_hint() -> str:
    return _WINDOWS_INSTALL_HINT if os.name == "nt" else _UNIX_INSTALL_HINT


def _checked_locations() -> str:
    configured = os.getenv("LIBREOFFICE_PATH", "").strip()
    paths = [configured] if configured else []
    paths.extend(str(candidate) for candidate in libreoffice_candidates()[:4])
    return "、".join(paths)


def convert_doc_to_docx(doc_path: Path) -> Path:
    """Convert a legacy .doc file to .docx and return the new path.

    Non-.doc paths are returned unchanged. Conversion requires LibreOffice;
    it is resolved from ``LIBREOFFICE_PATH``, PATH or common install
    directories. Missing binaries, startup failures and timeouts all raise a
    ``RuntimeError`` with an actionable message.
    """
    resolved = Path(doc_path).resolve()
    if resolved.suffix.lower() == ".pdf":
        from webapp.pdf_entry import PdfEntryRejected, prepare_pdf_document

        try:
            return prepare_pdf_document(resolved).document_path
        except PdfEntryRejected as error:
            LOGGER.warning(
                "PDF 入口校验未通过 file=%s errorCode=%s error=%s",
                resolved,
                error.code,
                error,
            )
            raise RuntimeError(f"[{error.code}] {error.message}") from error
    if resolved.suffix.lower() not in {".doc", ".docx"}:
        return resolved
    kind = sniff_document_format(resolved)
    if kind == "docx":
        if resolved.suffix.lower() == ".docx":
            return resolved
        # 后缀是 .doc、内容却是 OOXML：直接按 docx 处理，省掉 LibreOffice 转换
        target = resolved.with_suffix(".docx")
        shutil.copy2(resolved, target)
        LOGGER.info(
            "doc 后缀但内容为 docx，已按 docx 处理 file=%s target=%s",
            resolved,
            target,
        )
        return target
    if kind != "doc":
        raise RuntimeError(describe_document_format(kind))
    binary = find_libreoffice()
    if binary is None:
        LOGGER.error(
            "doc 转换失败：未找到 LibreOffice file=%s checked=%s",
            resolved,
            _checked_locations(),
        )
        raise RuntimeError(
            "当前环境未安装或未找到 LibreOffice，无法转换 .doc 文件。"
            + _install_hint()
        )

    out_dir = resolved.parent / "converted"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{resolved.stem}.docx"
    out_path.unlink(missing_ok=True)
    started = time.perf_counter()
    LOGGER.info(
        "doc 转换开始 file=%s sizeBytes=%d binary=%s output=%s",
        resolved,
        resolved.stat().st_size,
        binary,
        out_path,
    )
    try:
        result = subprocess.run(
            [
                str(binary),
                "--headless",
                "--convert-to",
                "docx",
                "--outdir",
                str(out_dir),
                str(resolved),
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=CONVERSION_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        LOGGER.error(
            "doc 转换超时 file=%s timeoutSeconds=%d",
            resolved,
            CONVERSION_TIMEOUT_SECONDS,
        )
        raise RuntimeError(
            f"LibreOffice 转换 .doc 文件超时（{CONVERSION_TIMEOUT_SECONDS} 秒），"
            "请检查文档是否损坏，或另存为 .docx 后重新上传。"
        ) from error
    except OSError as error:
        LOGGER.error(
            "doc 转换启动失败 file=%s binary=%s error=%s",
            resolved,
            binary,
            error,
        )
        raise RuntimeError(
            f"无法启动 LibreOffice（{binary}）：{error}。" + _install_hint()
        ) from error

    detail = (result.stderr or result.stdout or "").strip()
    if result.returncode != 0:
        LOGGER.error(
            "doc 转换失败 file=%s returnCode=%s detail=%s",
            resolved,
            result.returncode,
            detail,
        )
        raise RuntimeError(
            "LibreOffice 转换 .doc 文件失败"
            + (f"：{detail}" if detail else "。")
        )
    if not out_path.is_file():
        LOGGER.error(
            "doc 转换未生成输出 file=%s output=%s detail=%s",
            resolved,
            out_path,
            detail,
        )
        raise RuntimeError(
            f"LibreOffice 转换后未生成 .docx 文件：{out_path}"
            + (f"；{detail}" if detail else "")
        )
    LOGGER.info(
        "doc 转换完成 file=%s output=%s sizeBytes=%d durationMs=%.1f",
        resolved,
        out_path,
        out_path.stat().st_size,
        (time.perf_counter() - started) * 1000,
    )
    return out_path