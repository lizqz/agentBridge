"""Bounded ZIP extraction used by the upload path."""

from __future__ import annotations

import logging
import shutil
import stat
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .errors import ArchiveValidationError

LOGGER = logging.getLogger(__name__)
ZIP_UTF8_FLAG = 0x800
KNOWN_MOJIBAKE_FILENAMES = {
    "σ╖ÑΣ╜£σ«îµêÉµâàσå╡Φ»┤µÿÄ.md": "工作完成情况说明.md",
    "宸ヤ綔瀹屾垚鎯呭喌璇存槑.md": "工作完成情况说明.md",
}


@dataclass(frozen=True)
class ArchiveLimits:
    max_entries: int = 20_000
    max_total_bytes: int = 500 * 1024 * 1024
    max_file_bytes: int = 50 * 1024 * 1024
    max_compression_ratio: int = 200


def _validated_member_path(name: str, destination: Path) -> Path:
    normalized_name = name.replace("\\", "/")
    member = PurePosixPath(normalized_name)
    if (
        not normalized_name
        or "\x00" in normalized_name
        or member.is_absolute()
        or any(part in {"", ".", ".."} for part in member.parts)
        or (member.parts and ":" in member.parts[0])
    ):
        raise ArchiveValidationError(f"压缩包包含不安全路径：{name!r}")

    output_path = (destination / Path(*member.parts)).resolve()
    try:
        output_path.relative_to(destination.resolve())
    except ValueError as exc:
        raise ArchiveValidationError(f"压缩包路径越界：{name!r}") from exc
    return output_path


def _contains_cjk(value: str) -> bool:
    return any(
        "\u3400" <= character <= "\u4dbf"
        or "\u4e00" <= character <= "\u9fff"
        or "\uf900" <= character <= "\ufaff"
        for character in value
    )


def _looks_like_cp437_mojibake(value: str) -> bool:
    """Identify the visible artifacts produced by decoding GBK bytes as CP437."""

    return any(
        "\u2500" <= character <= "\u259f"
        or unicodedata.category(character).startswith("S")
        for character in value
        if ord(character) > 127
    )


def _repair_known_mojibake_filename(name: str) -> str:
    """Repair confirmed mojibake aliases without guessing at valid Chinese names."""

    repaired = name
    for mojibake, canonical in KNOWN_MOJIBAKE_FILENAMES.items():
        repaired = repaired.replace(mojibake, canonical)
    return repaired


def decoded_zip_member_name(info: zipfile.ZipInfo) -> str:
    """Recover confirmed UTF-8/GBK mojibake and legacy unflagged GBK names.

    ``zipfile`` has already decoded an unflagged name as CP437. Re-encoding it
    therefore recovers the original bytes. The fallback is intentionally
    conservative so a legitimate CP437 Western filename is not silently
    converted merely because the byte sequence also happens to be valid GBK.
    UTF-8-flagged Chinese names are otherwise left untouched; only aliases
    confirmed from actual uploaded artifacts are normalized.
    """

    name = _repair_known_mojibake_filename(info.filename)
    if info.flag_bits & ZIP_UTF8_FLAG or name.isascii():
        return name

    try:
        raw_name = name.encode("cp437")
    except UnicodeEncodeError:
        LOGGER.warning("ZIP 条目文件名无法恢复为 CP437 原始字节，将保留原名：%r", name)
        return name

    try:
        candidate = raw_name.decode("cp936")
    except UnicodeDecodeError:
        LOGGER.warning("ZIP 条目文件名无法按 GBK/CP936 恢复，将保留原名：%r", name)
        return name

    if (
        candidate != name
        and _contains_cjk(candidate)
        and not _contains_cjk(name)
        and _looks_like_cp437_mojibake(name)
    ):
        return _repair_known_mojibake_filename(candidate)

    return name


def safe_extract_zip(
    archive_path: str | Path,
    destination: str | Path,
    *,
    limits: ArchiveLimits | None = None,
) -> Path:
    """Extract a ZIP while rejecting traversal, links, encryption, and bombs."""

    archive = Path(archive_path)
    target = Path(destination)
    limits = limits or ArchiveLimits()

    if archive.suffix.lower() != ".zip":
        raise ArchiveValidationError("仅支持 .zip 格式的 Java 项目源码压缩包。")
    if not archive.is_file() or not zipfile.is_zipfile(archive):
        raise ArchiveValidationError("上传文件不是有效的 ZIP 压缩包。")

    target.mkdir(parents=True, exist_ok=True)
    seen_paths: set[str] = set()
    with zipfile.ZipFile(archive) as zip_file:
        members = zip_file.infolist()
        if not members:
            raise ArchiveValidationError("压缩包为空。")
        if len(members) > limits.max_entries:
            raise ArchiveValidationError(
                f"压缩包条目过多（{len(members)} > {limits.max_entries}）。"
            )

        declared_total = 0
        validated: list[tuple[zipfile.ZipInfo, Path, str]] = []
        for info in members:
            member_name = decoded_zip_member_name(info)
            output_path = _validated_member_path(member_name, target)
            path_key = str(output_path).casefold()
            if path_key in seen_paths:
                raise ArchiveValidationError(f"压缩包包含重复路径：{member_name!r}")
            seen_paths.add(path_key)

            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ArchiveValidationError(f"压缩包不允许符号链接：{member_name!r}")
            if info.flag_bits & 0x1:
                raise ArchiveValidationError(f"不支持加密的 ZIP 条目：{member_name!r}")
            if info.file_size > limits.max_file_bytes:
                raise ArchiveValidationError(f"单个文件解压后过大：{member_name!r}")

            declared_total += info.file_size
            if declared_total > limits.max_total_bytes:
                raise ArchiveValidationError("压缩包声明的解压总大小超过限制。")
            if info.file_size > 0 and (
                info.compress_size == 0
                or info.file_size / info.compress_size > limits.max_compression_ratio
            ):
                raise ArchiveValidationError(f"压缩比异常，疑似 ZIP 炸弹：{member_name!r}")
            validated.append((info, output_path, member_name))

        actual_total = 0
        for info, output_path, member_name in validated:
            if member_name.endswith("/"):
                output_path.mkdir(parents=True, exist_ok=True)
                continue
            output_path.parent.mkdir(parents=True, exist_ok=True)
            file_written = 0
            try:
                with zip_file.open(info, "r") as source, output_path.open("wb") as sink:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        file_written += len(chunk)
                        actual_total += len(chunk)
                        if file_written > limits.max_file_bytes:
                            raise ArchiveValidationError(
                                f"单个文件实际解压大小超限：{member_name!r}"
                            )
                        if actual_total > limits.max_total_bytes:
                            raise ArchiveValidationError("实际解压总大小超过限制。")
                        sink.write(chunk)
            except (zipfile.BadZipFile, RuntimeError) as exc:
                raise ArchiveValidationError(f"ZIP 条目解压失败：{member_name!r}") from exc

    return collapse_single_wrapper_directory(target)


def collapse_single_wrapper_directory(extraction_root: Path) -> Path:
    """Ignore macOS metadata and return a conventional single project folder."""

    children = [child for child in extraction_root.iterdir() if child.name != "__MACOSX"]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return extraction_root


def copy_archive(source: Path, destination: Path) -> None:
    """Small named helper retained for callers that need the uploaded artifact."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
