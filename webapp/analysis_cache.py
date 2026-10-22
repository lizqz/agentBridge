"""Content-addressed storage for reusable project-distillation results."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4


CACHE_SCHEMA_VERSION = 1
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_ARTIFACT_FILENAMES = {
    "template": "skeleton-template.v1.json",
    "markdown": "project-distillation-report.md",
    "json": "project-distillation-report.json",
}


def sha256_path(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class CachedDistillation:
    archive_sha256: str
    payload: dict[str, Any]
    artifact_paths: dict[str, Path]


class DistillationCache:
    """Persist stable API data and downloads under a ZIP content digest."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self._lock = threading.Lock()

    def archive_sha256(self, archive_path: str | Path) -> str:
        return sha256_path(archive_path)

    def load_archive(self, archive_path: str | Path) -> CachedDistillation | None:
        return self.load_digest(self.archive_sha256(archive_path))

    def load_digest(self, archive_sha256: str) -> CachedDistillation | None:
        if not _SHA256_RE.fullmatch(archive_sha256):
            return None
        cache_dir = self.root / archive_sha256
        manifest_path = cache_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeError):
            return None
        if (
            not isinstance(manifest, dict)
            or manifest.get("schemaVersion") != CACHE_SCHEMA_VERSION
            or manifest.get("archiveSha256") != archive_sha256
            or not isinstance(manifest.get("payload"), dict)
            or not isinstance(manifest.get("artifacts"), dict)
        ):
            return None

        artifact_paths: dict[str, Path] = {}
        for kind, metadata in manifest["artifacts"].items():
            expected_name = _ARTIFACT_FILENAMES.get(kind)
            if (
                expected_name is None
                or not isinstance(metadata, dict)
                or metadata.get("filename") != expected_name
                or not isinstance(metadata.get("sha256"), str)
                or not isinstance(metadata.get("sizeBytes"), int)
            ):
                return None
            path = cache_dir / expected_name
            try:
                if (
                    not path.is_file()
                    or path.stat().st_size != metadata["sizeBytes"]
                    or sha256_path(path) != metadata["sha256"]
                ):
                    return None
            except OSError:
                return None
            artifact_paths[kind] = path
        if "template" not in artifact_paths:
            return None
        return CachedDistillation(
            archive_sha256=archive_sha256,
            payload=copy.deepcopy(manifest["payload"]),
            artifact_paths=artifact_paths,
        )

    def store(
        self,
        archive_path: str | Path,
        payload: dict[str, Any],
        artifact_paths: dict[str, str | Path | None],
    ) -> CachedDistillation:
        archive_sha256 = self.archive_sha256(archive_path)
        serialized_payload = json.loads(
            json.dumps(payload, ensure_ascii=False, allow_nan=False)
        )
        with self._lock:
            existing = self.load_digest(archive_sha256)
            if existing is not None:
                return existing
            self.root.mkdir(parents=True, exist_ok=True)
            staging = self.root / f".{archive_sha256}.{uuid4().hex}.tmp"
            staging.mkdir(parents=False, exist_ok=False)
            try:
                artifacts: dict[str, dict[str, Any]] = {}
                for kind, filename in _ARTIFACT_FILENAMES.items():
                    source_value = artifact_paths.get(kind)
                    if not source_value:
                        continue
                    source = Path(source_value).expanduser().resolve()
                    if not source.is_file():
                        continue
                    destination = staging / filename
                    shutil.copyfile(source, destination)
                    artifacts[kind] = {
                        "filename": filename,
                        "sizeBytes": destination.stat().st_size,
                        "sha256": sha256_path(destination),
                    }
                if "template" not in artifacts:
                    raise ValueError("骨架蒸馏缓存缺少 skeleton-template.v1.json。")
                manifest = {
                    "schemaVersion": CACHE_SCHEMA_VERSION,
                    "archiveSha256": archive_sha256,
                    "payload": serialized_payload,
                    "artifacts": artifacts,
                }
                (staging / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                destination = self.root / archive_sha256
                if destination.exists():
                    if destination.is_dir():
                        shutil.rmtree(destination)
                    else:
                        destination.unlink()
                try:
                    staging.rename(destination)
                except FileExistsError:
                    concurrent = self.load_digest(archive_sha256)
                    if concurrent is None:
                        raise
            finally:
                shutil.rmtree(staging, ignore_errors=True)

        stored = self.load_digest(archive_sha256)
        if stored is None:
            raise OSError("骨架蒸馏缓存写入后校验失败。")
        return stored
