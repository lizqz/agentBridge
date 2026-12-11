"""PDF -> DOCX 转换与缓存。

设计约束：
- 转换在独立子进程中执行，带超时，避免坏 PDF 拖垮主服务；
- 缓存键包含源文件 sha256、转换器版本与选项；
- 使用文件锁 + 临时目录 + rename，保证并发下缓存不损坏；
- 失败不覆盖已有缓存。
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CONVERTER_NAME = "pdf2docx"
CONVERT_TIMEOUT_SECONDS = 180
MAX_PAGES = 200
MAX_CONCURRENCY = 2
CACHE_SCHEMA_VERSION = 1
STALE_LOCK_SECONDS = 600

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENCY)


class PdfConversionError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ConversionResult:
    path: Path
    cache_dir: Path
    source_sha256: str
    pages: int
    cache_hit: bool
    manifest: dict[str, Any]


def convert_pdf_to_docx(
    pdf_path: str | Path,
    *,
    pages: int = MAX_PAGES,
    cache_root: str | Path | None = None,
) -> ConversionResult:
    source = Path(pdf_path).resolve()
    if not source.is_file():
        raise PdfConversionError("PDF_NOT_FOUND", "PDF 文件不存在或已被移除。", status_code=400)

    source_sha = _sha256_file(source)
    converter_version = _converter_version()
    options = {"maxPages": int(pages)}
    key = _cache_key(source_sha, converter_version, options)
    root = _resolve_cache_root(cache_root)
    cache_dir = root / key
    docx_path = cache_dir / "converted.docx"

    cached = _read_valid_manifest(cache_dir)
    if cached is not None:
        return ConversionResult(
            path=docx_path,
            cache_dir=cache_dir,
            source_sha256=source_sha,
            pages=int(cached.get("pages") or 0),
            cache_hit=True,
            manifest=cached,
        )

    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / f"{key}.lock"
    _SEMAPHORE.acquire()
    try:
        _acquire_lock(lock_path)
        try:
            cached = _read_valid_manifest(cache_dir)
            if cached is not None:
                return ConversionResult(
                    path=docx_path,
                    cache_dir=cache_dir,
                    source_sha256=source_sha,
                    pages=int(cached.get("pages") or 0),
                    cache_hit=True,
                    manifest=cached,
                )
            temp_dir = Path(tempfile.mkdtemp(prefix=f"{key}.", dir=str(root)))
            try:
                temp_docx = temp_dir / "converted.docx"
                started = time.monotonic()
                _run_worker(source, temp_docx, pages)
                _validate_docx(temp_docx)
                duration_ms = (time.monotonic() - started) * 1000
                manifest = {
                    "schemaVersion": CACHE_SCHEMA_VERSION,
                    "sourceName": source.name,
                    "sourceSha256": source_sha,
                    "sourceBytes": source.stat().st_size,
                    "pages": int(pages),
                    "converter": {
                        "name": CONVERTER_NAME,
                        "version": converter_version,
                        "options": options,
                        "optionsHash": _options_hash(options),
                    },
                    "createdAt": datetime.now(UTC).isoformat(),
                    "durationMs": round(duration_ms, 1),
                    "docxSha256": _sha256_file(temp_docx),
                    "docxBytes": temp_docx.stat().st_size,
                    "cacheKey": key,
                }
                _write_json(temp_dir / "manifest.json", manifest)
                _promote_directory(temp_dir, cache_dir)
            finally:
                if temp_dir.exists():
                    shutil.rmtree(temp_dir, ignore_errors=True)
        finally:
            _release_lock(lock_path)
    finally:
        _SEMAPHORE.release()

    return ConversionResult(
        path=docx_path,
        cache_dir=cache_dir,
        source_sha256=source_sha,
        pages=int(pages),
        cache_hit=False,
        manifest=manifest,
    )


def default_cache_root() -> Path:
    configured = os.getenv("DOCUMENT_PDF_CACHE_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / ".cache" / "agentbridge-pdf").resolve()


def _resolve_cache_root(cache_root: str | Path | None) -> Path:
    root = Path(cache_root).expanduser().resolve() if cache_root else default_cache_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        root = (Path(tempfile.gettempdir()) / "agentbridge-pdf").resolve()
        root.mkdir(parents=True, exist_ok=True)
    return root


def _cache_key(source_sha: str, converter_version: str, options: dict[str, Any]) -> str:
    payload = f"{source_sha}:{CONVERTER_NAME}:{converter_version}:{_options_hash(options)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _options_hash(options: dict[str, Any]) -> str:
    encoded = json.dumps(options, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _converter_version() -> str:
    try:
        return importlib.metadata.version(CONVERTER_NAME)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _read_valid_manifest(cache_dir: Path) -> dict[str, Any] | None:
    manifest_path = cache_dir / "manifest.json"
    docx_path = cache_dir / "converted.docx"
    if not manifest_path.is_file() or not docx_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if manifest.get("schemaVersion") != CACHE_SCHEMA_VERSION:
        return None
    expected = manifest.get("docxSha256")
    if not expected or _sha256_file(docx_path) != expected:
        return None
    return manifest


def _acquire_lock(lock_path: Path, *, timeout: float = CONVERT_TIMEOUT_SECONDS + 30) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            return
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > STALE_LOCK_SECONDS:
                    lock_path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise PdfConversionError(
                    "PDF_CONVERSION_BUSY",
                    "PDF 正在转换中，请稍后重试。",
                    status_code=503,
                ) from None
            time.sleep(0.2)


def _release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _run_worker(source: Path, output: Path, pages: int) -> None:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
    # 强制子进程用 UTF-8 输出；父进程也按 UTF-8 解码，避免中文 Windows
    # 默认 GBK 造成 UnicodeDecodeError 把真正的转换错误吞掉。
    environment["PYTHONIOENCODING"] = "utf-8"
    command = [
        sys.executable,
        "-m",
        "webapp.pdf_worker",
        str(source),
        str(output),
        str(int(pages)),
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(PROJECT_ROOT),
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CONVERT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise PdfConversionError(
            "PDF_CONVERSION_TIMEOUT",
            f"PDF 转换超时（{CONVERT_TIMEOUT_SECONDS} 秒），请拆分页数或改用 .docx。",
        ) from error
    except OSError as error:
        raise PdfConversionError(
            "PDF_CONVERSION_FAILED",
            f"无法启动 PDF 转换进程：{error}",
        ) from error

    if completed.returncode != 0 or not output.is_file():
        detail = _worker_error_message(completed.stdout, completed.stderr)
        raise PdfConversionError(
            "PDF_CONVERSION_FAILED",
            f"PDF 转换失败：{detail}",
        )
    if output.stat().st_size <= 0:
        raise PdfConversionError("PDF_CONVERSION_EMPTY", "PDF 转换产物为空。")


def _worker_error_message(stdout: str, stderr: str) -> str:
    for stream in (stderr, stdout):
        for line in reversed((stream or "").splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if payload.get("error"):
                return str(payload["error"])
    tail = (stderr or stdout or "").strip().splitlines()
    return tail[-1][:300] if tail else "未知错误"


def _validate_docx(path: Path) -> None:
    if not path.is_file() or path.stat().st_size <= 0:
        raise PdfConversionError("PDF_CONVERSION_EMPTY", "PDF 转换未生成有效 docx。")
    try:
        from docx import Document

        document = Document(str(path))
    except Exception as error:  # 第三方解析异常统一转成转换错误
        raise PdfConversionError(
            "PDF_CONVERSION_FAILED",
            f"PDF 转换产物无法打开：{error}",
        ) from error
    if not document.paragraphs and not document.tables:
        raise PdfConversionError(
            "PDF_CONVERSION_EMPTY",
            "PDF 转换产物没有任何文本或表格，请改用 .docx。",
        )


def _promote_directory(temp_dir: Path, cache_dir: Path) -> None:
    if cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)
    try:
        os.replace(str(temp_dir), str(cache_dir))
    except OSError:
        shutil.copytree(temp_dir, cache_dir, dirs_exist_ok=False)
        shutil.rmtree(temp_dir, ignore_errors=True)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(str(temporary), str(path))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
