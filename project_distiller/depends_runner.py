"""Depends CLI invocation and strict graph normalization."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import DependsEnvironmentError, DependsExecutionError, DependsOutputError
from .models import DependencyEdge, JavaClass

LOGGER = logging.getLogger(__name__)

DEFAULT_DEPENDS_JAR = Path(__file__).resolve().parent / "vendor/depends/depends-0.9.7.jar"
DEFAULT_DEPENDS_SHA256 = "004b232f258b15a85195accb37905a339a01de7b99ea5029be3fc0ea8d3664e7"
IGNORED_PARTS = {".git", ".idea", ".gradle", "target", "build", "node_modules"}
PROBLEM_LOG_RE = re.compile(
    r"(^|\s)(ERROR|FATAL)(\s|:)|\b(?:Exception|Error):",
    re.IGNORECASE | re.MULTILINE,
)
PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*;", re.MULTILINE)
IMPORT_RE = re.compile(
    r"^\s*import\s+(?:static\s+)?([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+)\s*;",
    re.MULTILINE,
)
ANNOTATION_RE = re.compile(
    r"@((?:[A-Za-z_$][\w$]*\.)*[A-Za-z_$][\w$]*)(?:\s*\(([^)]*)\))?"
)
TYPE_DECLARATION_RE = re.compile(
    r"(?P<prefix>(?:\s*@[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*(?:\s*\([^)]*\))?\s*)*)"
    r"(?:public\s+|protected\s+|private\s+|abstract\s+|final\s+|sealed\s+|non-sealed\s+|static\s+)*"
    r"(?:class|interface|enum|record|@interface)\s+(?P<name>[A-Za-z_$][\w$]*)"
)


@dataclass(frozen=True)
class SourceInventoryItem:
    path: Path
    relative_path: str
    qualified_name: str
    production: bool
    annotations: tuple[str, ...]


@dataclass(frozen=True)
class DependsGraphs:
    classes: tuple[JavaClass, ...]
    edges: tuple[DependencyEdge, ...]
    file_graph: dict[str, Any]
    structure_graph: dict[str, Any]
    metadata: dict[str, Any]


class DependsRunner:
    def __init__(
        self,
        jar_path: str | Path | None = None,
        *,
        java_command: str = "java",
        timeout_seconds: int = 240,
        minimum_coverage: float = 0.95,
    ) -> None:
        configured_jar = jar_path or os.getenv("DEPENDS_JAR_PATH") or DEFAULT_DEPENDS_JAR
        self.jar_path = Path(configured_jar).expanduser().resolve()
        self.java_command = java_command
        self.timeout_seconds = timeout_seconds
        self.minimum_coverage = minimum_coverage

    def analyze(
        self,
        project_root: str | Path,
        output_dir: str | Path,
        *,
        progress_callback: Callable[[str, str], None] | None = None,
    ) -> DependsGraphs:
        source_root = Path(project_root).resolve()
        output_root = Path(output_dir).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        inventory = discover_java_sources(source_root)
        if not inventory:
            raise DependsOutputError("压缩包中没有找到 Java 源文件。")

        java_executable = self._validate_environment()
        graphs: dict[str, dict[str, Any]] = {}
        logs: dict[str, str] = {}
        started = time.perf_counter()
        LOGGER.info(
            "Depends 依赖图分析开始 projectRoot=%s outputDir=%s sources=%d java=%s jar=%s",
            source_root,
            output_root,
            len(inventory),
            java_executable,
            self.jar_path,
        )
        for granularity in ("file", "structure"):
            if progress_callback is not None:
                progress_callback(granularity, "start")
            graph, log = self._run_granularity(
                java_executable,
                source_root,
                output_root,
                granularity,
            )
            graphs[granularity] = graph
            logs[granularity] = log
            if progress_callback is not None:
                progress_callback(granularity, "complete")

        result = normalize_graphs(
            source_root,
            inventory,
            graphs["file"],
            graphs["structure"],
            self.minimum_coverage,
            logs,
        )
        LOGGER.info(
            "Depends 依赖图分析完成 projectRoot=%s classes=%d edges=%d durationMs=%.1f",
            source_root,
            len(result.classes),
            len(result.edges),
            (time.perf_counter() - started) * 1000,
        )
        return result

    def _validate_environment(self) -> str:
        java_executable = shutil.which(self.java_command)
        if not java_executable:
            raise DependsEnvironmentError(
                "未找到 Java 运行时。请安装 JRE/JDK 8 或更高版本，"
                f"并确保 {self.java_command!r} 在 PATH 中。"
            )
        if not self.jar_path.is_file():
            raise DependsEnvironmentError(
                "未找到 Depends CLI JAR："
                f"{self.jar_path}。请将 depends-0.9.7.jar 放到默认目录，"
                "或通过 DEPENDS_JAR_PATH 指定。"
            )
        if not zipfile.is_zipfile(self.jar_path):
            raise DependsEnvironmentError(f"Depends CLI JAR 损坏或不完整：{self.jar_path}")
        if self.jar_path == DEFAULT_DEPENDS_JAR.resolve():
            digest = hashlib.sha256()
            with self.jar_path.open("rb") as jar_file:
                for chunk in iter(lambda: jar_file.read(1024 * 1024), b""):
                    digest.update(chunk)
            actual_hash = digest.hexdigest()
            if actual_hash != DEFAULT_DEPENDS_SHA256:
                raise DependsEnvironmentError(
                    "内置 Depends CLI JAR 校验和不匹配，可能已损坏或被替换："
                    f"expected={DEFAULT_DEPENDS_SHA256}, actual={actual_hash}"
                )
        try:
            probe = subprocess.run(
                [java_executable, "-version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DependsEnvironmentError(f"Java 运行时不可用：{exc}") from exc
        if probe.returncode != 0:
            diagnostic = _bounded_log(probe.stderr or probe.stdout)
            raise DependsEnvironmentError(f"Java 运行时检查失败：{diagnostic}")
        try:
            jar_probe = subprocess.run(
                [java_executable, "-jar", str(self.jar_path), "--help"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DependsEnvironmentError(f"Depends CLI 启动检查失败：{exc}") from exc
        if jar_probe.returncode != 0 or "Usage: depends" not in (
            (jar_probe.stdout or "") + (jar_probe.stderr or "")
        ):
            diagnostic = _bounded_log(jar_probe.stderr or jar_probe.stdout)
            raise DependsEnvironmentError(f"Depends CLI JAR 无法启动：{diagnostic}")
        return java_executable

    def _run_granularity(
        self,
        java_executable: str,
        source_root: Path,
        output_root: Path,
        granularity: str,
    ) -> tuple[dict[str, Any], str]:
        output_name = "project"
        command = [
            java_executable,
            "-Xmx2g",
            "-jar",
            str(self.jar_path),
            "--detail",
            "--auto-include",
            "-f",
            "json",
            "-g",
            granularity,
            "-d",
            str(output_root),
            "java",
            str(source_root),
            output_name,
        ]
        try:
            started = time.perf_counter()
            LOGGER.info(
                "Depends 子进程开始 granularity=%s timeoutSeconds=%d jar=%s",
                granularity,
                self.timeout_seconds,
                self.jar_path,
            )
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
                cwd=source_root,
            )
        except subprocess.TimeoutExpired as exc:
            LOGGER.error(
                "Depends 子进程超时 granularity=%s timeoutSeconds=%d",
                granularity,
                self.timeout_seconds,
            )
            raise DependsExecutionError(
                f"Depends {granularity} 图解析超时（{self.timeout_seconds} 秒）。"
            ) from exc
        except OSError as exc:
            LOGGER.error("Depends 子进程启动失败 granularity=%s error=%s", granularity, exc)
            raise DependsExecutionError(f"无法启动 Depends：{exc}") from exc

        log = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
        if completed.returncode != 0:
            LOGGER.error(
                "Depends 子进程失败 granularity=%s returnCode=%s durationMs=%.1f logTail=%s",
                granularity,
                completed.returncode,
                (time.perf_counter() - started) * 1000,
                _bounded_log(log),
            )
            raise DependsExecutionError(
                f"Depends {granularity} 图解析失败（退出码 {completed.returncode}）："
                f"\n{_bounded_log(log)}"
            )
        if PROBLEM_LOG_RE.search(log):
            LOGGER.error(
                "Depends 子进程日志出现错误 granularity=%s logTail=%s",
                granularity,
                _bounded_log(log),
            )
            raise DependsExecutionError(
                f"Depends {granularity} 图日志中出现解析错误，已停止生成空结果："
                f"\n{_bounded_log(log)}"
            )

        output_path = output_root / f"{output_name}-{granularity}.json"
        graph = load_and_validate_graph(output_path, granularity)
        LOGGER.info(
            "Depends 子进程完成 granularity=%s durationMs=%.1f logChars=%d output=%s",
            granularity,
            (time.perf_counter() - started) * 1000,
            len(log),
            output_path,
        )
        return graph, log


def _bounded_log(value: str, limit: int = 4_000) -> str:
    text = value.strip()
    return text if len(text) <= limit else text[-limit:]


def discover_java_sources(project_root: Path) -> list[SourceInventoryItem]:
    result: list[SourceInventoryItem] = []
    for path in sorted(project_root.rglob("*.java")):
        relative = path.relative_to(project_root)
        if any(part in IGNORED_PARTS for part in relative.parts):
            continue
        production = not _is_test_source(relative)
        package_name, primary_name, annotations = inspect_primary_type(path)
        if not primary_name:
            continue
        qualified_name = f"{package_name}.{primary_name}" if package_name else primary_name
        result.append(
            SourceInventoryItem(
                path=path.resolve(),
                relative_path=relative.as_posix(),
                qualified_name=qualified_name,
                production=production,
                annotations=annotations,
            )
        )
    return result


def _is_test_source(relative_path: Path) -> bool:
    lowered = [part.lower() for part in relative_path.parts]
    return (
        "test" in lowered
        or "tests" in lowered
        or "src/test/java" in relative_path.as_posix().lower()
    )


def inspect_primary_type(path: Path) -> tuple[str, str | None, tuple[str, ...]]:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", None, ()
    package_match = PACKAGE_RE.search(source)
    package_name = package_match.group(1) if package_match else ""
    imports = {name.rsplit(".", 1)[-1]: name for name in IMPORT_RE.findall(source)}
    stem = path.stem
    fallback: tuple[str, tuple[str, ...]] | None = None
    for match in TYPE_DECLARATION_RE.finditer(source):
        annotations = tuple(
            f"{imports.get(name, name)}({arguments.strip()})"
            if arguments
            else imports.get(name, name)
            for name, arguments in ANNOTATION_RE.findall(match.group("prefix") or "")
        )
        candidate = (match.group("name"), annotations)
        if candidate[0] == stem:
            return package_name, candidate[0], candidate[1]
        if fallback is None:
            fallback = candidate
    if fallback:
        return package_name, fallback[0], fallback[1]
    return package_name, None, ()


def load_and_validate_graph(path: Path, granularity: str) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size == 0:
        raise DependsOutputError(f"Depends 未生成 {granularity} 图文件：{path}")
    try:
        graph = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DependsOutputError(f"Depends {granularity} 图不是有效 JSON：{exc}") from exc
    if not isinstance(graph, dict) or graph.get("schemaVersion") != "1.0":
        raise DependsOutputError(f"Depends {granularity} 图 schemaVersion 不受支持。")
    variables = graph.get("variables")
    cells = graph.get("cells")
    if not isinstance(variables, list) or not all(isinstance(item, str) for item in variables):
        raise DependsOutputError(f"Depends {granularity} 图 variables 结构无效。")
    if not variables:
        raise DependsOutputError(f"Depends {granularity} 图没有节点，不能作为正常结果。")
    if not isinstance(cells, list):
        raise DependsOutputError(f"Depends {granularity} 图 cells 结构无效。")
    for index, cell in enumerate(cells):
        if not isinstance(cell, dict):
            raise DependsOutputError(f"Depends {granularity} 图 cells[{index}] 不是对象。")
        src, dest = cell.get("src"), cell.get("dest")
        if not isinstance(src, int) or not isinstance(dest, int):
            raise DependsOutputError(f"Depends {granularity} 图 cells[{index}] 索引无效。")
        if not (0 <= src < len(variables) and 0 <= dest < len(variables)):
            raise DependsOutputError(f"Depends {granularity} 图 cells[{index}] 索引越界。")
        values = cell.get("values")
        if not isinstance(values, dict) or not values:
            raise DependsOutputError(f"Depends {granularity} 图 cells[{index}] 缺少依赖类型。")
    return graph


def normalize_graphs(
    project_root: Path,
    inventory: list[SourceInventoryItem],
    file_graph: dict[str, Any],
    structure_graph: dict[str, Any],
    minimum_coverage: float,
    logs: dict[str, str],
) -> DependsGraphs:
    file_variables = file_graph["variables"]
    covered_paths = {_normalize_graph_path(value, project_root) for value in file_variables}
    inventory_paths = {item.relative_path for item in inventory}
    covered_inventory = inventory_paths & covered_paths
    coverage = len(covered_inventory) / len(inventory_paths)
    if coverage < minimum_coverage:
        missing = sorted(inventory_paths - covered_inventory)
        preview = "、".join(missing[:8])
        raise DependsOutputError(
            f"Depends Java 源文件覆盖率不足：{len(covered_inventory)}/{len(inventory_paths)} "
            f"({coverage:.1%})，要求至少 {minimum_coverage:.0%}。未覆盖示例：{preview}"
        )

    type_names = {
        value[: -len("|Type")]
        for value in structure_graph["variables"]
        if value.endswith("|Type") and value != "built-in|Type"
    }
    production = [item for item in inventory if item.production]
    matched_production = [item for item in production if item.qualified_name in type_names]
    type_coverage = len(matched_production) / len(production) if production else 0.0
    if not production:
        raise DependsOutputError("压缩包只包含测试源码，没有可分类的生产 Java 类。")
    if type_coverage < minimum_coverage:
        missing = [item.qualified_name for item in production if item.qualified_name not in type_names]
        raise DependsOutputError(
            f"Depends 结构图的生产类覆盖率不足："
            f"{len(matched_production)}/{len(production)} ({type_coverage:.1%})，"
            f"未覆盖示例：{'、'.join(missing[:8])}"
        )

    classes = tuple(
        JavaClass(
            qualified_name=item.qualified_name,
            simple_name=item.qualified_name.rsplit(".", 1)[-1],
            package_name=item.qualified_name.rpartition(".")[0],
            source_file=item.relative_path,
            annotations=item.annotations,
        )
        for item in matched_production
    )
    edges = build_class_edges(classes, inventory, file_graph, structure_graph, project_root)
    return DependsGraphs(
        classes=classes,
        edges=edges,
        file_graph=file_graph,
        structure_graph=structure_graph,
        metadata={
            "engine": "Depends CLI",
            "file_graph_nodes": len(file_graph["variables"]),
            "file_graph_edges": len(file_graph["cells"]),
            "structure_graph_nodes": len(structure_graph["variables"]),
            "structure_graph_edges": len(structure_graph["cells"]),
            "java_source_files": len(inventory),
            "production_java_source_files": len(production),
            "source_coverage": coverage,
            "production_type_coverage": type_coverage,
            "depends_log_tail": {key: _bounded_log(value, 1_000) for key, value in logs.items()},
        },
    )


def _normalize_graph_path(value: str, project_root: Path) -> str:
    path = Path(value)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(project_root).as_posix()
        except ValueError:
            return path.as_posix()
    return value.replace("\\", "/").lstrip("./")


def build_class_edges(
    classes: tuple[JavaClass, ...],
    inventory: list[SourceInventoryItem],
    file_graph: dict[str, Any],
    structure_graph: dict[str, Any],
    project_root: Path,
) -> tuple[DependencyEdge, ...]:
    class_names = {item.qualified_name for item in classes}
    path_to_class = {item.relative_path: item.qualified_name for item in inventory}
    aggregated: dict[tuple[str, str], set[str]] = {}

    file_variables = file_graph["variables"]
    for cell in file_graph["cells"]:
        src_path = _normalize_graph_path(file_variables[cell["src"]], project_root)
        dest_path = _normalize_graph_path(file_variables[cell["dest"]], project_root)
        source = path_to_class.get(src_path)
        target = path_to_class.get(dest_path)
        if source in class_names and target in class_names and source != target:
            aggregated.setdefault((source, target), set()).update(cell["values"].keys())

    structure_variables = structure_graph["variables"]
    sorted_names = sorted(class_names, key=len, reverse=True)
    for cell in structure_graph["cells"]:
        source = _owner_class(structure_variables[cell["src"]], sorted_names)
        target = _owner_class(structure_variables[cell["dest"]], sorted_names)
        if source and target and source != target:
            aggregated.setdefault((source, target), set()).update(cell["values"].keys())

    return tuple(
        DependencyEdge(source=source, target=target, types=tuple(sorted(types)))
        for (source, target), types in sorted(aggregated.items())
    )


def _owner_class(entity: str, sorted_class_names: Iterable[str]) -> str | None:
    bare = entity.rsplit("|", 1)[0]
    for class_name in sorted_class_names:
        if bare == class_name or bare.startswith(class_name + "."):
            return class_name
    return None
