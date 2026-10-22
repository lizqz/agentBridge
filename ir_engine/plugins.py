"""GeneratorPlugin 协议与注册表。

插件允许第三方扩展生成产物，但不允许覆盖核心文件。
按 priority 升序应用，priority 数字越小优先级越高。
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from ir_engine.managed import ProjectWriter


class PluginCoreConflictError(Exception):
    """插件试图覆盖核心产物文件时抛出。"""


# 核心文件模式：插件不可覆盖
_CORE_PATTERNS = (
    "pom.xml",
    "*/pom.xml",
    "README.md",
    "*.java",
    "*/src/main/java/**/*.java",
    ".ir-engine-*",
    "scaffold-manifest.json",
    "generation-manifest.json",
)


def _is_core_file(relative_path: str) -> bool:
    """判断相对路径是否命中核心文件模式。"""
    for pattern in _CORE_PATTERNS:
        if fnmatch.fnmatch(relative_path, pattern):
            return True
    return False


@runtime_checkable
class GeneratorPlugin(Protocol):
    """生成器插件协议。

    第三方实现此接口以扩展工程产物。
    """

    name: str
    version: str
    priority: int  # 数字越小优先级越高
    supported_roles: tuple[str, ...]

    def render(self, context: dict[str, Any]) -> dict[str, str]:
        """根据 IR 上下文渲染产物，返回 {相对路径: 内容}。

        不允许覆盖核心文件（pom.xml、*.java 等）。
        """
        ...

    def validate(self, context: dict[str, Any]) -> list[str]:
        """可选：插件自己的验证逻辑，返回问题列表。"""
        ...


    template_dir: Path


@dataclass
class _PluginEntry:
    """注册表中的插件条目。"""
    plugin: GeneratorPlugin
    files_written: list[str] = field(default_factory=list)


class PluginRegistry:
    """插件注册表与应用器。"""

    def __init__(self) -> None:
        self._entries: list[_PluginEntry] = []

    def register(self, plugin: GeneratorPlugin) -> None:
        """注册插件。"""
        self._entries.append(_PluginEntry(plugin=plugin))

    def sorted_plugins(self) -> list[GeneratorPlugin]:
        """按 (priority, name) 升序返回插件列表。"""
        return [
            entry.plugin
            for entry in sorted(self._entries, key=lambda e: (e.plugin.priority, e.plugin.name))
        ]

    def apply(self, context: dict[str, Any], writer: ProjectWriter) -> list[dict[str, Any]]:
        """按优先级依次应用所有插件，写入产物。

        返回每个插件的 [{name, version, files}] 元数据。
        """
        results: list[dict[str, Any]] = []
        for entry in sorted(self._entries, key=lambda e: (e.plugin.priority, e.plugin.name)):
            plugin = entry.plugin
            files = plugin.render(context)
            for rel_path, content in files.items():
                rel_posix = rel_path.replace("\\", "/")
                if _is_core_file(rel_posix):
                    raise PluginCoreConflictError(
                        f"插件 {plugin.name} 试图覆盖核心文件：{rel_posix}"
                    )
                writer.write(writer.project_dir / rel_posix, content)
                entry.files_written.append(rel_posix)
            results.append({
                "name": plugin.name,
                "version": plugin.version,
                "priority": plugin.priority,
                "files": entry.files_written,
            })
        return results
