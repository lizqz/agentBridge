"""Managed/user zone separation for deterministic project generation.

Two mechanisms are provided, mirroring OpenAPI Generator / Projen practice:

1. ``.ir-engine-ignore`` — file-level protection. Relative paths matching a
   rule are never written or deleted by the generator (user zone).
2. Managed anchors — region-level protection inside otherwise managed files.
   Everything between ``ir-engine:managed:start`` / ``ir-engine:managed:end``
   markers is regenerated; code outside the markers is preserved across
   regeneration runs.

Both mechanisms are deliberately text-based and free of third-party
dependencies so that generation stays deterministic.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from ir_engine.common import write_text

IGNORE_FILE = ".ir-engine-ignore"

# Language-agnostic marker shapes. Java uses ``//``; the comment token is
# part of the source so merges stay syntactically valid even without us.
START_MARKER_RE = re.compile(
    r"^(?P<indent>\s*)//\s*ir-engine:managed:start\s*(?P<region>[\w.-]*)\s*$"
)
END_MARKER = "// ir-engine:managed:end"
END_MARKER_RE = re.compile(r"^\s*//\s*ir-engine:managed:end\s*$")


def start_marker(region: str) -> str:
    """Build a start marker line for the given managed region id."""
    return f"// ir-engine:managed:start {region}"


def end_marker() -> str:
    """Build an end marker line; regions are closed by position, not by id."""
    return END_MARKER

DEFAULT_IGNORE_CONTENT = """\
# .ir-engine-ignore
# 相对工程根目录的路径规则；命中规则的文件不会被生成器覆盖或删除。
# 语法：每行一个 glob（fnmatch），# 开头为注释，! 开头为取反（后写优先）。
# 不含 / 的规则匹配任意一层的文件名；含 / 的规则匹配工程相对 POSIX 路径。
#
# 示例：
# src/main/java/com/example/manual/**
# **/custom/*Manual.java
# !src/main/java/com/example/manual/KeepMe.java
"""


@dataclass(frozen=True)
class IgnoreRules:
    """gitignore-lite path rules used to protect the user zone."""

    patterns: tuple[tuple[bool, str], ...] = ()

    @classmethod
    def parse(cls, lines: Iterable[str]) -> "IgnoreRules":
        parsed: list[tuple[bool, str]] = []
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = False
            if line.startswith("!"):
                negated = True
                line = line[1:].strip()
            if line:
                parsed.append((negated, line.replace("\\", "/")))
        return cls(tuple(parsed))

    @classmethod
    def load(cls, project_dir: Path) -> "IgnoreRules":
        path = project_dir / IGNORE_FILE
        if not path.is_file():
            return cls()
        return cls.parse(path.read_text(encoding="utf-8").splitlines())

    def matches(self, relative_posix: str) -> bool:
        target = relative_posix.replace("\\", "/")
        parts = target.split("/")
        ignored = False
        for negated, pattern in self.patterns:
            hit = False
            if "/" in pattern:
                # Directory-style rule: match the path and fnmatch directory
                # wildcards against any path prefix.
                hit = fnmatch.fnmatch(target, pattern)
                if not hit and pattern.endswith("/**"):
                    hit = target.startswith(pattern[:-3])
                if not hit and "/" not in pattern.rstrip("/"):
                    hit = fnmatch.fnmatch(target, pattern.rstrip("/") + "/*")
            else:
                # Basename rule: match any single path component.
                hit = any(fnmatch.fnmatch(part, pattern) for part in parts)
            if hit:
                ignored = not negated
        return ignored


def ensure_ignore_file(project_dir: Path) -> bool:
    """Create the default ignore file on scaffold. Returns True if created."""
    path = project_dir / IGNORE_FILE
    if path.exists():
        return False
    write_text(path, DEFAULT_IGNORE_CONTENT)
    return True


@dataclass
class ManagedRegion:
    region: str
    start_index: int
    end_index: int  # index of the end-marker line; == len(lines) if unterminated
    inner: list[str]


def _regions(lines: list[str]) -> dict[str, list[ManagedRegion]]:
    found: dict[str, list[ManagedRegion]] = {}
    index = 0
    while index < len(lines):
        match = START_MARKER_RE.match(lines[index])
        if not match:
            index += 1
            continue
        region = match.group("region") or "default"
        end_index = index + 1
        while end_index < len(lines) and not END_MARKER_RE.match(lines[end_index]):
            end_index += 1
        # end_index 指向 end 锚点行；未闭合时等于 len(lines)。
        inner = lines[index + 1 : end_index]
        found.setdefault(region, []).append(
            ManagedRegion(region, index, end_index, inner)
        )
        if end_index >= len(lines):
            # 未闭合区域：文件剩余部分均为区域内容。
            break
        index = end_index + 1
    return found


def merge_managed(existing_text: str, generated_text: str) -> str:
    """Merge freshly generated text into an existing managed file.

    The *generated* text defines the file structure. For each managed region
    in the generated text, the previous user body of the same region id in
    *existing_text* is preserved (regions with repeated ids pair in order).

    Rules:
    - If either side has no managed anchors, the generated text wins
      (whole-file management, identical to previous behaviour).
    - User code outside managed regions follows the structure of the newly
      generated file; persistent user code belongs in stable regions.
    """
    generated_lines = generated_text.splitlines()
    existing_lines = existing_text.splitlines()
    generated_regions = _regions(generated_lines)
    existing_regions = _regions(existing_lines)
    if not generated_regions or not existing_regions:
        return generated_text

    # Snapshot user bodies per region id; within each id bodies stay in
    # encounter order because _regions scans top-down.
    user_bodies: dict[str, list[list[str]]] = {}
    for regions in existing_regions.values():
        for region in regions:
            user_bodies.setdefault(region.region, []).append(list(region.inner))

    # Flat ordered list of generated regions (start_index ascending).
    ordered_regions = sorted(
        (region for regions in generated_regions.values() for region in regions),
        key=lambda region: region.start_index,
    )

    result: list[str] = []
    cursor = 0
    consumption: dict[str, int] = {}
    for region in ordered_regions:
        result.extend(generated_lines[cursor : region.start_index + 1])
        queue = user_bodies.get(region.region, [])
        order = consumption.get(region.region, 0)
        consumption[region.region] = order + 1
        if order < len(queue):
            result.extend(queue[order])
        else:
            result.extend(region.inner)
        if region.end_index < len(generated_lines):
            # 闭合区域：补回 end 锚点行。
            result.append(generated_lines[region.end_index])
            cursor = region.end_index + 1
        else:
            cursor = region.end_index
    result.extend(generated_lines[cursor:])
    return "\n".join(result).rstrip() + "\n"


def strip_anchor_lines(text: str) -> str:
    """Remove managed anchor lines (validator helper)."""
    kept = [
        line
        for line in text.splitlines()
        if not START_MARKER_RE.match(line) and not END_MARKER_RE.match(line)
    ]
    return "\n".join(kept)


@dataclass
class WriteOutcome:
    path: str
    status: str  # "written" | "merged" | "ignored"


class ProjectWriter:
    """Write project files while honouring the managed/user boundary."""

    def __init__(self, project_dir: Path, rules: IgnoreRules | None = None) -> None:
        self.project_dir = project_dir.resolve()
        self.rules = rules or IgnoreRules()
        self.outcomes: list[WriteOutcome] = []

    def _relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.project_dir).as_posix()

    def is_ignored(self, path: Path) -> bool:
        return self.rules.matches(self._relative(path))

    def write(
        self,
        path: Path,
        content: str,
        *,
        merge: bool = False,
    ) -> WriteOutcome:
        relative = self._relative(path)
        if self.rules.matches(relative):
            outcome = WriteOutcome(relative, "ignored")
            self.outcomes.append(outcome)
            return outcome
        if merge and path.is_file():
            content = merge_managed(path.read_text(encoding="utf-8"), content)
            status = "merged"
        else:
            status = "written"
        write_text(path, content)
        outcome = WriteOutcome(relative, status)
        self.outcomes.append(outcome)
        return outcome

    @property
    def emitted_paths(self) -> list[str]:
        return [item.path for item in self.outcomes if item.status != "ignored"]

    @property
    def skipped_paths(self) -> list[str]:
        return [item.path for item in self.outcomes if item.status == "ignored"]
