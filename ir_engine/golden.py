"""Golden-file 确定性测试基础设施。

首次生成时保存产物 SHA-256 到 golden-manifest.json，
后续每次生成后逐文件比对，确保相同 IR 产出字节级一致的工程。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ir_engine.common import sha256_file, write_text

GOLDEN_MANIFEST = "golden-manifest.json"

# 排除的脚手架文件（不参与 golden-file 比对）
_EXCLUDED_NAMES = {
    ".ir-engine-output",
    ".ir-engine-ignore",
    "scaffold-manifest.json",
    "generation-manifest.json",
    "golden-manifest.json",
    "workflow-report.json",
}


def _collect_project_files(project_dir: Path) -> dict[str, str]:
    """收集项目中所有文件（排除脚手架）的相对路径 → SHA-256。"""
    project_dir = project_dir.resolve()
    result: dict[str, str] = {}
    for path in sorted(project_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name in _EXCLUDED_NAMES:
            continue
        rel = path.relative_to(project_dir).as_posix()
        result[rel] = sha256_file(path)
    return result


def save_golden_files(project_dir: Path, golden_dir: Path) -> dict[str, str]:
    """保存项目产物的 golden-file 基线。

    返回 golden-manifest 的内容。
    """
    golden_dir = golden_dir.resolve()
    golden_dir.mkdir(parents=True, exist_ok=True)
    manifest = _collect_project_files(project_dir)
    write_text(
        golden_dir / GOLDEN_MANIFEST,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
    )
    return manifest


def check_golden_files(project_dir: Path, golden_dir: Path) -> dict[str, Any]:
    """逐文件比对项目产物与 golden-file 基线。

    返回 {passed, matched, mismatched, missing, extra}。
    """
    golden_dir = golden_dir.resolve()
    manifest_path = golden_dir / GOLDEN_MANIFEST
    if not manifest_path.is_file():
        return {
            "passed": False,
            "matched": [],
            "mismatched": [],
            "missing": [],
            "extra": [],
            "reason": "golden 目录不存在或缺少 golden-manifest.json",
        }
    try:
        golden_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {
            "passed": False,
            "matched": [],
            "mismatched": [],
            "missing": [],
            "extra": [],
            "reason": "golden-manifest.json 解析失败",
        }

    actual = _collect_project_files(project_dir)

    matched: list[str] = []
    mismatched: list[dict[str, str]] = []
    missing: list[str] = []
    extra: list[str] = []

    for rel, expected_sha in golden_manifest.items():
        actual_sha = actual.get(rel)
        if actual_sha is None:
            missing.append(rel)
        elif actual_sha == expected_sha:
            matched.append(rel)
        else:
            mismatched.append({
                "path": rel,
                "expected": expected_sha[:12],
                "actual": actual_sha[:12],
            })

    for rel in actual:
        if rel not in golden_manifest:
            extra.append(rel)

    return {
        "passed": not mismatched and not missing,
        "matched": matched,
        "mismatched": mismatched,
        "missing": missing,
        "extra": extra,
    }
