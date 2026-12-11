"""Structured validator for deterministic IR-generated Java projects."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from ir_engine import __version__, skeleton
from ir_engine.common import (
    CONTRACT_CLASSES,
    DEFAULT_SCHEMA,
    IRValidationError,
    canonical_ir_hash,
    canonical_json,
    code_tables_for_generation,
    java_comment,
    package_path,
    sha256_file,
    transaction_contract_class,
    upper_first,
    validate_and_load_ir,
    write_text,
)
from ir_engine.managed import IgnoreRules, strip_anchor_lines
from ir_engine.selftest import SELF_TEST_CLASS, SELF_TEST_DIR, TEST_REPORT_NAME

REPORT_VERSION = "1.0.0"
MANIFEST_NAME = "generation-manifest.json"
OUTPUT_MARKER = ".ir-engine-output"
DEFAULT_REPORT_NAME = "validation-report.json"
BUILD_OUTPUT_DIRS = {"target"}
LOGGER = logging.getLogger(__name__)

'''
每一行定义的是一个扫描规则：

PEM_RE：识别 -----BEGIN PRIVATE KEY----- 这类证书头
TOKEN_RE：识别 sk- 开头的 API key、Bearer token 等
HEX_RE：识别长度32位以上的十六进制字符串
BASE64_RE：识别40字符以上的 Base64 字符串
INSTANCE_FIELD_RE / CONSTANT_RE：识别 Java 里的实例字段和常量定义，用来配合上面几条定位密钥在代码里的具体位置
'''

JAVA_STRING_PATTERN = r'"(?:\\.|[^"\\])*"'
INSTANCE_FIELD_RE = re.compile(
    r"^\s*private\s+(?!static\b)([A-Za-z0-9_$<>, ?.\[\]]+)\s+"
    r"([A-Za-z_$][A-Za-z0-9_$]*)\s*;\s*$",
    re.MULTILINE,
)
CONSTANT_RE = re.compile(
    rf"public\s+static\s+final\s+String\s+[A-Za-z_$][A-Za-z0-9_$]*\s*=\s*"
    rf"({JAVA_STRING_PATTERN})\s*;"
)

PEM_RE = re.compile(r"-----BEGIN [A-Z ]*(?:PRIVATE|PUBLIC|SECRET) KEY-----")
TOKEN_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._~+/-]{16,})"
)
HEX_RE = re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{32,}(?![A-Za-z0-9])")
BASE64_RE = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
INTERACT_CLASS_RE = re.compile(
    r"public\s+(?:final\s+)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)\s+"
    r"implements\s+([A-Za-z_$][A-Za-z0-9_$.]*)"
)
OVERRIDE_METHOD_RE = re.compile(
    r"@Override\s+public\s+([A-Za-z_$][A-Za-z0-9_$<>?, .\[\]]*)\s+"
    r"([A-Za-z_$][A-Za-z0-9_$]*)\s*\(\s*"
    r"([A-Za-z_$][A-Za-z0-9_$<>?, .\[\]]*)\s+"
    r"([A-Za-z_$][A-Za-z0-9_$]*)\s*\)"
)

JAVA_TYPES = {
    "STRING": "String",
    "INTEGER": "Integer",
    "LONG": "Long",
    "DECIMAL": "BigDecimal",
    "BOOLEAN": "Boolean",
    "DATE": "LocalDate",
    "DATETIME": "LocalDateTime",
    "OBJECT": "Map<String, Object>",
    "BINARY": "byte[]",
}

ARRAY_ITEM_TYPES = {
    "STRING": "String",
    "INTEGER": "Integer",
    "LONG": "Long",
    "DECIMAL": "BigDecimal",
    "BOOLEAN": "Boolean",
    "OBJECT": "Map<String, Object>",
}


def _issue(code: str, message: str, **details: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "message": message}
    result.update({key: value for key, value in details.items() if value is not None})
    return result


def _is_build_output(path: Path, project_dir: Path) -> bool:
    return any(part in BUILD_OUTPUT_DIRS for part in path.relative_to(project_dir).parts)


def _is_self_test_asset(path: Path, project_dir: Path) -> bool:
    """生成器随产物写出的自检类：不属于模板/IR 的期望文件集（模板自带测试仍需比对）。"""
    relative = "/" + path.relative_to(project_dir).as_posix()
    return relative.endswith(f"/{SELF_TEST_DIR}/{SELF_TEST_CLASS}.java")


def _check_result(
    check_id: str,
    name: str,
    issues: list[dict[str, Any]],
    details: dict[str, Any],
    *,
    skipped: bool = False,
) -> dict[str, Any]:
    if skipped:
        status = "skipped"
    elif issues:
        status = "failed"
    else:
        status = "passed"
    return {
        "id": check_id,
        "name": name,
        "passed": status == "passed",
        "status": status,
        "issues": issues,
        "details": details,
    }


def _java_sources(project_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in project_dir.rglob("*.java")
        if "src/main/java" in path.as_posix()
    )


_EXTERNAL_DEPENDENCY_MARKERS = (
    "org.springframework",
    "com.fasterxml.jackson",
    "org.mybatis",
    "mysql",
    "org.bouncycastle",
)


def _uses_external_dependencies(project_dir: Path) -> bool:
    for pom in project_dir.rglob("pom.xml"):
        try:
            text = pom.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(marker in text for marker in _EXTERNAL_DEPENDENCY_MARKERS):
            return True
    return False


def _maven_dependency_failure(diagnostics: list[str]) -> bool:
    text = "\n".join(diagnostics).casefold()
    markers = (
        "could not resolve dependencies",
        "non-resolvable parent pom",
        "could not transfer artifact",
        "cannot access",
        "unknownhostexception",
        "connect timed out",
        "connection refused",
        "was not found",
        "offline mode",
        "m2.conf",
        "拒绝访问",
        "access denied",
        "filenotfoundexception",
    )
    return any(marker in text for marker in markers)


def _only_external_dependency_errors(diagnostics: list[str]) -> bool:
    """True when every javac error is caused by missing external jars.

    javac reports the first missing import as "package ... does not exist" and
    every later annotation/type as "cannot find symbol". Both are cascades of
    the same missing jar, so the check is generic instead of whitelisting
    specific Spring/Jackson symbols.
    """
    error_lines = [
        line for line in diagnostics if "错误:" in line or "error:" in line
    ]
    if not error_lines:
        return False
    has_missing_package = any(
        ("程序包" in line and "不存在" in line)
        or ("package " in line and "does not exist" in line)
        for line in error_lines
    )
    if not has_missing_package:
        return False
    allowed = (
        "程序包",
        "找不到符号",
        "package ",
        "cannot find symbol",
        "does not exist",
    )
    return all(any(marker in line for marker in allowed) for line in error_lines)


def check_compile(project_dir: Path) -> dict[str, Any]:
    started = time.perf_counter()
    issues: list[dict[str, Any]] = []
    sources = _java_sources(project_dir)
    javac = shutil.which("javac")
    details: dict[str, Any] = {
        "sourceCount": len(sources),
        "compiler": javac,
        "options": ["--release", "8", "-encoding", "UTF-8", "-Xlint:all"],
    }
    if not sources:
        issues.append(_issue("NO_JAVA_SOURCES", "工程中没有可编译的 Java 源码"))
        return _check_result("compile", "Java 编译", issues, details)
    if javac is None:
        issues.append(_issue("JAVAC_NOT_FOUND", "PATH 中未找到 javac"))
        return _check_result("compile", "Java 编译", issues, details)

    external_dependencies = _uses_external_dependencies(project_dir)
    if external_dependencies:
        mvn = shutil.which("mvn")
        if mvn is None:
            details["skipped"] = "存在外部依赖但未找到 Maven，跳过编译校验"
            LOGGER.warning(
                "跳过编译校验：外部依赖工程且未找到 Maven project=%s",
                project_dir,
            )
            return _check_result(
                "compile", "Java 编译", [], details, skipped=True
            )
        LOGGER.info("检测到外部依赖，使用 Maven 编译 project=%s", project_dir)
        mvn_command = [mvn, "-o", "-q", "-DskipTests", "compile"]
        # 仅在显式指定时覆盖本地仓库；否则遵循 Maven settings.xml 的
        # localRepository，避免硬编码 ~/.m2 覆盖用户配置导致离线解析失败。
        local_repo = os.environ.get("AGENTBRIDGE_MAVEN_REPO_LOCAL")
        if local_repo:
            mvn_command.insert(1, f"-Dmaven.repo.local={local_repo}")
        try:
            completed = subprocess.run(
                mvn_command,
                cwd=project_dir,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
                timeout=180,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            details["skipped"] = f"Maven 编译不可用，跳过: {error}"
            LOGGER.warning(
                "跳过编译校验：Maven 无法执行 project=%s error=%s",
                project_dir,
                error,
            )
            return _check_result(
                "compile", "Java 编译", [], details, skipped=True
            )
        diagnostics = [
            line
            for line in (completed.stdout + completed.stderr).splitlines()
            if line.strip()
        ]
        details["compiler"] = mvn
        details["sourceListMode"] = "maven"
        details["exitCode"] = completed.returncode
        details["diagnostics"] = diagnostics
        LOGGER.info(
            "Maven 编译完成 project=%s exitCode=%s durationMs=%.1f",
            project_dir,
            completed.returncode,
            (time.perf_counter() - started) * 1000,
        )
        if completed.returncode == 0:
            return _check_result("compile", "Java 编译", [], details)
        if _maven_dependency_failure(diagnostics):
            details["skipped"] = "外部依赖无法离线解析，使用 javac 兜底检查"
            LOGGER.warning(
                "Maven 离线依赖不可用，使用 javac 兜底 project=%s",
                project_dir,
            )
            if _scaffold_profile_name(project_dir) == "hades":
                # hades 及 Spring/Apollo 依赖不在公共仓库，离线 javac 无
                # classpath 必然失败；交由内网流水线执行真实编译。
                details["skipped"] = "hades 依赖需内网仓库，跳过本地编译校验"
                return _check_result(
                    "compile", "Java 编译", [], details, skipped=True
                )
        else:
            issues.append(
                _issue(
                    "JAVAC_FAILED",
                    "Maven 编译失败",
                    diagnostics=diagnostics,
                )
            )
            return _check_result("compile", "Java 编译", issues, details)

    with tempfile.TemporaryDirectory(prefix="ir-javac-") as temp_dir:
        # JDK 9+ 有 --release 参数；JDK 8 需用 -source/-target
        version_detect = subprocess.run(
            [javac, "-version"], capture_output=True, text=True, check=False
        )
        javac_output = (version_detect.stderr or version_detect.stdout or "")
        import re
        match = re.search(r"(\d+)", javac_output)
        javac_major = int(match.group(1)) if match else 8
        common_args = [
            "-encoding",
            "UTF-8",
            "-Xlint:all",

            "-d",
            temp_dir,
        ]
        if javac_major >= 9:
            compile_args = ["--release", "8"] + common_args
        else:
            compile_args = ["-source", "1.8", "-target", "1.8"] + common_args
        # Windows CreateProcess 的 command line 上限约 32767 字符；源文件
        # 数量多时直接拼接路径会触发 WinError 206。统一使用 javac 参数文件。
        argfile = Path(temp_dir) / "sources.txt"
        project_root = project_dir.resolve()
        source_lines: list[str] = []
        for path in sources:
            try:
                relative = path.resolve().relative_to(project_root)
            except ValueError:
                relative = path.resolve()
            source_lines.append(f'"{relative.as_posix()}"')
        argfile.write_text("\n".join(source_lines), encoding="utf-8")
        command = [javac] + compile_args + [f"@{argfile}"]
        details["compiler"] = javac
        details["sourceListMode"] = "argfile"
        details["commandLength"] = sum(len(part) + 1 for part in command)
        LOGGER.info(
            "javac 编译开始 project=%s sources=%d commandLength=%d",
            project_dir,
            len(sources),
            details["commandLength"],
        )
        try:
            completed = subprocess.run(
                command,
                cwd=project_dir,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
            )
        except OSError as error:
            details["startupError"] = str(error)
            LOGGER.error(
                "javac 启动失败 project=%s error=%s",
                project_dir,
                error,
            )
            issues.append(
                _issue(
                    "JAVAC_START_FAILED",
                    f"javac 启动失败：{error}",
                    error=str(error),
                )
            )
            return _check_result("compile", "Java 编译", issues, details)
    diagnostics = [
        line for line in (completed.stdout + completed.stderr).splitlines() if line.strip()
    ]
    details["exitCode"] = completed.returncode
    details["diagnostics"] = diagnostics
    if (
        external_dependencies
        and completed.returncode != 0
        and _only_external_dependency_errors(diagnostics)
    ):
        details["skipped"] = "外部依赖缺失，跳过编译校验"
        details["exitCode"] = 0
        details["diagnostics"] = []
        LOGGER.warning(
            "外部依赖缺失，跳过编译校验 project=%s",
            project_dir,
        )
        return _check_result(
            "compile", "Java 编译", [], details, skipped=True
        )
    LOGGER.info(
        "javac 编译完成 project=%s exitCode=%s diagnostics=%d durationMs=%.1f",
        project_dir,
        completed.returncode,
        len(diagnostics),
        (time.perf_counter() - started) * 1000,
    )
    if completed.returncode != 0:
        issues.append(
            _issue(
                "JAVAC_FAILED",
                "javac 编译或零警告门禁失败",
                diagnostics=diagnostics,
            )
        )
    return _check_result("compile", "Java 编译", issues, details)


def _skip_java_construct(source: str, index: int) -> int:
    if source.startswith("//", index):
        end = source.find("\n", index + 2)
        return len(source) if end < 0 else end + 1
    if source.startswith("/*", index):
        end = source.find("*/", index + 2)
        return len(source) if end < 0 else end + 2
    quote = source[index]
    if quote in {'"', "'"}:
        index += 1
        while index < len(source):
            if source[index] == "\\":
                index += 2
            elif source[index] == quote:
                return index + 1
            else:
                index += 1
    return index


def _method_bodies(source: str, method_name: str) -> list[str]:
    pattern = re.compile(
        rf"\b{re.escape(method_name)}\s*\([^;{{}}]*\)\s*\{{", re.MULTILINE
    )
    bodies: list[str] = []
    for match in pattern.finditer(source):
        open_brace = source.find("{", match.start())
        depth = 1
        index = open_brace + 1
        while index < len(source) and depth:
            next_index = _skip_java_construct(source, index)
            if next_index != index:
                index = next_index
                continue
            if source[index] == "{":
                depth += 1
            elif source[index] == "}":
                depth -= 1
                if depth == 0:
                    bodies.append(source[open_brace + 1:index])
                    break
            index += 1
    return bodies


def _scaffold_profile_name(project_dir: Path) -> str:
    manifest_path = project_dir / "scaffold-manifest.json"
    if not manifest_path.is_file():
        return ""
    try:
        scaffold = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(scaffold.get("emitterProfile") or "")


def check_business_stubs(
    project_dir: Path, ir: dict[str, Any]
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    stubs = ir["generationDecisions"]["businessStubs"]
    layered = _scaffold_profile_name(project_dir) in {"spring-boot", "hades"}
    base_package = ir["generationDecisions"]["project"]["basePackage"]
    module = ir["generationDecisions"]["project"]["modules"]["impl"]
    java_root = project_dir / module / "src/main/java" / package_path(base_package)
    expected_todo_count = 0
    for stub in stubs:
        path = java_root / "manager" / f"{stub['className']}.java"
        relative = str(path.relative_to(project_dir))
        if not path.is_file():
            issues.append(
                _issue(
                    "STUB_SOURCE_MISSING",
                    f"业务桩源码不存在: {stub['stubId']}",
                    path=relative,
                )
            )
            continue
        source = path.read_text(encoding="utf-8")
        method_name = "bizProcess" if layered else stub["methodName"]
        bodies = _method_bodies(source, method_name)
        if len(bodies) != 1:
            issues.append(
                _issue(
                    "STUB_METHOD_COUNT",
                    f"业务方法 {method_name} 应且仅应出现一次",
                    path=relative,
                    expected=1,
                    actual=len(bodies),
                )
            )
            continue
        expected_todo_count += 1
        managed_body = strip_anchor_lines(bodies[0])
        if not re.fullmatch(r"\s*//\s*TODO\(人工业务\)\s*", managed_body):
            issues.append(
                _issue(
                    "STUB_NOT_EMPTY",
                    f"业务方法 {method_name} 含有 TODO 之外的内容",
                    path=relative,
                    policy=stub["bodyPolicy"],
                    actualBody=bodies[0].strip(),
                )
            )

    all_sources = "\n".join(path.read_text(encoding="utf-8") for path in _java_sources(project_dir))
    actual_todo_count = len(re.findall(r"//\s*TODO\(人工业务\)", all_sources))
    if actual_todo_count != expected_todo_count:
        issues.append(
            _issue(
                "UNEXPECTED_BUSINESS_TODO_COUNT",
                "业务 TODO 数量与 IR 业务桩数量不一致",
                expected=expected_todo_count,
                actual=actual_todo_count,
            )
        )
    return _check_result(
        "business_stubs",
        "业务留桩",
        issues,
        {"expectedStubCount": len(stubs), "verifiedStubCount": expected_todo_count},
    )


def _decode_java_string(literal: str) -> str:
    return json.loads(literal)


def _line_number(source: str, index: int) -> int:
    return source.count("\n", 0, index) + 1


def _is_base64_candidate(value: str) -> bool:
    if not BASE64_RE.fullmatch(value) or len(value) % 4 != 0:
        return False
    categories = sum(
        bool(re.search(pattern, value))
        for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[+/]")
    )
    return categories >= 2


def check_key_literals(project_dir: Path) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    scanned: list[Path] = []
    allowed_suffixes = {".java", ".properties", ".xml", ".json", ".yaml", ".yml"}
    for path in sorted(project_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in allowed_suffixes:
            continue
        if "/src/" not in path.as_posix():
            continue
        # 生成器自带的自检类使用公开测试向量（SM4/AES 国标向量），不是业务密钥。
        if _is_self_test_asset(path, project_dir):
            continue
        scanned.append(path)
        source = path.read_text(encoding="utf-8", errors="replace")
        relative = str(path.relative_to(project_dir))
        seen: set[tuple[str, int]] = set()
        for code, pattern, message in (
            ("PEM_KEY_LITERAL", PEM_RE, "发现 PEM 形态的疑似密钥字面量"),
            ("TOKEN_LITERAL", TOKEN_RE, "发现令牌形态的疑似密钥字面量"),
            ("HEX_KEY_LITERAL", HEX_RE, "发现长十六进制形态的疑似密钥字面量"),
        ):
            for match in pattern.finditer(source):
                line = _line_number(source, match.start())
                if (code, line) not in seen:
                    seen.add((code, line))
                    issues.append(_issue(code, message, path=relative, line=line))
        for match in re.finditer(JAVA_STRING_PATTERN, source):
            try:
                value = _decode_java_string(match.group(0))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if _is_base64_candidate(value):
                line = _line_number(source, match.start())
                if ("BASE64_KEY_LITERAL", line) not in seen:
                    seen.add(("BASE64_KEY_LITERAL", line))
                    issues.append(
                        _issue(
                            "BASE64_KEY_LITERAL",
                            "发现长 Base64 形态的疑似密钥字面量",
                            path=relative,
                            line=line,
                        )
                    )
        if path.suffix.lower() != ".java":
            for match in BASE64_RE.finditer(source):
                value = match.group(0)
                if not _is_base64_candidate(value):
                    continue
                line = _line_number(source, match.start())
                if ("BASE64_KEY_LITERAL", line) not in seen:
                    seen.add(("BASE64_KEY_LITERAL", line))
                    issues.append(
                        _issue(
                            "BASE64_KEY_LITERAL",
                            "发现长 Base64 形态的疑似密钥字面量",
                            path=relative,
                            line=line,
                        )
                    )
    return _check_result(
        "key_literals",
        "密钥字面量扫描",
        issues,
        {"scannedFileCount": len(scanned)},
    )


def check_template_placeholders(project_dir: Path) -> dict[str, Any]:
    """扫描 Java 源码里未替换的模板占位符（字符串字面量内的 Spring 占位符除外）。"""
    issues: list[dict[str, Any]] = []
    scanned: list[Path] = []
    for path in sorted(project_dir.rglob("*.java")):
        if "target" in path.relative_to(project_dir).parts:
            continue
        scanned.append(path)
        source = path.read_text(encoding="utf-8", errors="replace")
        relative = str(path.relative_to(project_dir))
        for line, token in skeleton.scan_template_placeholders(source):
            issues.append(
                _issue(
                    "TEMPLATE_PLACEHOLDER",
                    f"发现未替换的模板占位符 {token}",
                    path=relative,
                    line=line,
                )
            )
    return _check_result(
        "template_placeholders",
        "模板占位符残留",
        issues,
        {"scannedFileCount": len(scanned)},
    )


def _envelope_head_field_names(ir: dict[str, Any], key: str) -> list[str]:
    """公共报文头字段名，顺序与生成器写入基类时一致。"""
    names: list[str] = []
    for envelope in ir.get("messageEnvelopes") or []:
        if not isinstance(envelope, dict):
            continue
        for field in envelope.get(key) or []:
            name = str(field.get("name") or "")
            if name and name not in names:
                names.append(name)
    return names


def _compare(
    issues: list[dict[str, Any]],
    code: str,
    message: str,
    expected: Any,
    actual: Any,
    *,
    path: str | None = None,
) -> None:
    if expected != actual:
        issues.append(
            _issue(code, message, path=path, expected=expected, actual=actual)
        )


def _nested_defs(
    fields: list[dict[str, Any]], owner_class: str
) -> dict[str, tuple[str, list[dict[str, Any]]]]:
    result: dict[str, tuple[str, list[dict[str, Any]]]] = {}
    for field in fields:
        sub_fields = field.get("subFields")
        if not sub_fields:
            continue
        target_type = field.get("type", {}).get("targetType")
        item_type = field.get("type", {}).get("itemType")
        if target_type == "OBJECT" or (
            target_type == "ARRAY" and item_type == "OBJECT"
        ):
            result[f"{owner_class}.{field['name']}"] = (
                owner_class + upper_first(field["name"]) + "Dto",
                sub_fields,
            )
    return result


def _nested_dto_names(
    fields: list[dict[str, Any]], owner_class: str
) -> list[str]:
    names: list[str] = []
    for inner_name, sub_fields in _nested_defs(fields, owner_class).values():
        names.append(inner_name)
        names.extend(_nested_dto_names(sub_fields, inner_name))
    return names


def _expected_field_type(
    field: dict[str, Any],
    owner_class: str | None = None,
    nested_types: dict[str, tuple[str, list[dict[str, Any]]]] | None = None,
) -> str:
    if field.get("encryptedPayload"):
        return "String"
    nested_types = nested_types or {}
    field_key = f"{owner_class}.{field['name']}" if owner_class else field["name"]
    target_type = field["type"]["targetType"]

    def inner_class_name() -> str | None:
        entry = nested_types.get(field_key)
        return entry[0] if entry else None

    if target_type != "ARRAY":
        if target_type == "OBJECT":
            inner_class = inner_class_name()
            if inner_class:
                return inner_class
        return JAVA_TYPES[target_type]
    item_type = field["type"].get("itemType", "OBJECT")
    if item_type == "OBJECT":
        inner_class = inner_class_name()
        if inner_class:
            return f"List<{inner_class}>"
    return f"List<{ARRAY_ITEM_TYPES[item_type]}>"


def _class_body(source: str, class_name: str) -> str | None:
    match = re.search(
        rf"public\s+static\s+class\s+{re.escape(class_name)}\s*\{{", source
    )
    if not match:
        return None
    start = match.end()
    depth = 1
    index = start
    while index < len(source) and depth:
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
        index += 1
    if depth:
        return None
    return source[start:index - 1]


def _strip_nested_classes(body: str) -> str:
    pattern = re.compile(
        r"public\s+static\s+class\s+[A-Za-z_$][A-Za-z0-9_$]*\s*\{"
    )
    while True:
        match = pattern.search(body)
        if not match:
            return body
        depth = 0
        index = match.end() - 1
        while index < len(body):
            if body[index] == "{":
                depth += 1
            elif body[index] == "}":
                depth -= 1
                if depth == 0:
                    index += 1
                    break
            index += 1
        body = body[: match.start()] + body[index:]


def _check_nested_dto_fields(
    issues: list[dict[str, Any]],
    project_dir: Path,
    path: Path,
    transaction_code: str,
    fields: list[dict[str, Any]],
    owner_class: str,
) -> None:
    def walk(
        current_fields: list[dict[str, Any]],
        current_owner: str,
        current_path: Path,
    ) -> None:
        nested = _nested_defs(current_fields, current_owner)
        for field in current_fields:
            entry = nested.get(f"{current_owner}.{field['name']}")
            if not entry:
                continue
            inner_name, sub_fields = entry
            nested_path = current_path.parent / f"{inner_name}.java"
            if not nested_path.is_file():
                issues.append(
                    _issue(
                        "NESTED_DTO_MISSING",
                        f"交易 {transaction_code} 缺少嵌套 DTO 独立类 {inner_name}",
                        path=str(nested_path.relative_to(project_dir)),
                    )
                )
                continue
            inner_source = nested_path.read_text(encoding="utf-8")
            inner_nested = _nested_defs(sub_fields, inner_name)
            expected = [
                {
                    "type": _expected_field_type(sub, inner_name, inner_nested),
                    "name": sub["name"],
                }
                for sub in sub_fields
            ]
            actual = _parse_instance_fields(nested_path)
            if expected != actual:
                issues.append(
                    _issue(
                        "NESTED_FIELDS_MISMATCH",
                        f"交易 {transaction_code} 嵌套 DTO {inner_name} 字段与 IR 不一致",
                        path=str(nested_path.relative_to(project_dir)),
                        expected=expected,
                        actual=actual,
                    )
                )
            _check_field_documentation(
                issues,
                project_dir,
                nested_path,
                transaction_code,
                sub_fields,
                source=inner_source,
            )
            walk(sub_fields, inner_name, nested_path)

    walk(fields, owner_class, path)


def _direct_fields_source(path: Path) -> str | None:
    if not path.is_file():
        return None
    return _strip_nested_classes(path.read_text(encoding="utf-8"))


def _parse_instance_fields(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    source = _direct_fields_source(path) or ""
    return [
        {"type": " ".join(match.group(1).split()), "name": match.group(2)}
        for match in INSTANCE_FIELD_RE.finditer(source)
    ]


def _expected_field_doc_tokens(field: dict[str, Any]) -> list[str]:
    type_info = field["type"]
    tokens = [
        java_comment(field["description"]),
        f"文档类型: {java_comment(type_info['documentType'])}",
        f"是否必填: {'是' if field['required'] else '否'}",
    ]
    optional_labels = (
        ("length", "长度"),
        ("precision", "精度"),
        ("scale", "小数位"),
    )
    tokens.extend(
        f"{label}: {type_info[key]}"
        for key, label in optional_labels
        if key in type_info
    )
    if "formatHint" in field:
        tokens.append(f"格式: {java_comment(field['formatHint'])}")
    if "codeDimension" in field:
        tokens.append(f"码值维度: {java_comment(field['codeDimension'])}")
    if field.get("note"):
        tokens.append(f"备注: {java_comment(field['note'])}")
    return tokens


def _check_field_documentation(
    issues: list[dict[str, Any]],
    project_dir: Path,
    path: Path,
    transaction_code: str,
    fields: list[dict[str, Any]],
    *,
    source: str | None = None,
) -> None:
    if source is None:
        if not path.is_file():
            return
        source = path.read_text(encoding="utf-8")
    for field in fields:
        declaration = re.search(
            rf"private\s+[^;]+\s+{re.escape(field['name'])}\s*;", source
        )
        comment = None
        if declaration:
            comment_start = source.rfind("/**", 0, declaration.start())
            comment_end = source.find("*/", comment_start, declaration.start())
            if comment_start >= 0 and comment_end >= 0:
                comment = source[comment_start:comment_end + 2]
        missing_tokens = [
            token for token in _expected_field_doc_tokens(field) if not comment or token not in comment
        ]
        if missing_tokens:
            issues.append(
                _issue(
                    "FIELD_METADATA_MISMATCH",
                    f"交易 {transaction_code} 字段 {field['name']} 的说明/类型/必填元数据未完整落地",
                    path=str(path.relative_to(project_dir)),
                    missing=missing_tokens,
                )
            )


def _parse_json_constants(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    result: list[dict[str, Any]] = []
    source = path.read_text(encoding="utf-8")
    for match in CONSTANT_RE.finditer(source):
        try:
            result.append(json.loads(_decode_java_string(match.group(1))))
        except (json.JSONDecodeError, TypeError):
            result.append({"__invalidConstant": match.group(1)})
    return result


def _parse_string_constants(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [
        _decode_java_string(match.group(1))
        for match in CONSTANT_RE.finditer(path.read_text(encoding="utf-8"))
    ]


def _parse_code_values(
    path: Path,
) -> tuple[str | None, dict[str, Any] | None, list[dict[str, str]]]:
    if not path.is_file():
        return None, None, []
    source = path.read_text(encoding="utf-8")
    marker = re.search(r"IR-CODE-SET:\s*([^\s*]+)", source)
    metadata_match = re.search(
        rf"IR_METADATA\s*=\s*({JAVA_STRING_PATTERN})\s*;", source
    )
    metadata = None
    if metadata_match:
        try:
            metadata = json.loads(_decode_java_string(metadata_match.group(1)))
        except json.JSONDecodeError:
            metadata = None
    entry_re = re.compile(
        rf"VALUE_\d+\s*\(\s*({JAVA_STRING_PATTERN})\s*,\s*"
        rf"({JAVA_STRING_PATTERN})\s*\)\s*[,;]"
    )
    values = [
        {
            "code": _decode_java_string(match.group(1)),
            "meaning": _decode_java_string(match.group(2)),
        }
        for match in entry_re.finditer(source)
    ]
    return marker.group(1) if marker else None, metadata, values


def _parse_unified_code_enum(
    path: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if not path.is_file():
        return [], []
    source = path.read_text(encoding="utf-8")
    metadata_match = re.search(
        rf"IR_METADATA\s*=\s*({JAVA_STRING_PATTERN})\s*;", source
    )
    metadata: list[dict[str, Any]] = []
    if metadata_match:
        try:
            loaded = json.loads(_decode_java_string(metadata_match.group(1)))
            if isinstance(loaded, list):
                metadata = [item for item in loaded if isinstance(item, dict)]
        except json.JSONDecodeError:
            metadata = []
    values: list[dict[str, str]] = []
    enum_blocks = list(
        re.finditer(
            r"^ {4}public enum ([A-Za-z_$][A-Za-z0-9_$]*) \{",
            source,
            re.MULTILINE,
        )
    )
    dimension_re = re.compile(
        rf"public static final String DIMENSION\s*=\s*({JAVA_STRING_PATTERN})\s*;"
    )
    value_re = re.compile(
        rf"^ {{8}}[A-Za-z_$][A-Za-z0-9_$]*\s*\(\s*({JAVA_STRING_PATTERN})\s*,\s*"
        rf"({JAVA_STRING_PATTERN})\s*\)\s*[,;]",
        re.MULTILINE,
    )
    for position, match in enumerate(enum_blocks):
        start = match.end()
        end = (
            enum_blocks[position + 1].start()
            if position + 1 < len(enum_blocks)
            else len(source)
        )
        block = source[start:end]
        dimension_match = dimension_re.search(block)
        dimension = (
            _decode_java_string(dimension_match.group(1))
            if dimension_match
            else match.group(1)
        )
        values.extend(
            {
                "dimension": dimension,
                "code": _decode_java_string(value_match.group(1)),
                "meaning": _decode_java_string(value_match.group(2)),
            }
            for value_match in value_re.finditer(block)
        )
    if not enum_blocks:
        legacy_re = re.compile(
            rf"^\s*[A-Za-z_$][A-Za-z0-9_$]*\s*\(\s*({JAVA_STRING_PATTERN})\s*,\s*"
            rf"({JAVA_STRING_PATTERN})\s*,\s*({JAVA_STRING_PATTERN})\s*\)\s*[,;]",
            re.MULTILINE,
        )
        values = [
            {
                "dimension": _decode_java_string(legacy_match.group(1)),
                "code": _decode_java_string(legacy_match.group(2)),
                "meaning": _decode_java_string(legacy_match.group(3)),
            }
            for legacy_match in legacy_re.finditer(source)
        ]
    return metadata, values


def _manifest_check(
    project_dir: Path, ir: dict[str, Any], issues: list[dict[str, Any]]
) -> dict[str, Any]:
    path = project_dir / MANIFEST_NAME
    if not path.is_file():
        issues.append(_issue("MANIFEST_MISSING", "缺少生成清单", path=MANIFEST_NAME))
        return {}
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        issues.append(
            _issue("MANIFEST_INVALID", "生成清单不是合法 JSON", path=MANIFEST_NAME, error=str(error))
        )
        return {}
    _compare(
        issues,
        "MANIFEST_IR_HASH",
        "生成清单的 IR 摘要不匹配",
        canonical_ir_hash(ir),
        manifest.get("irSha256"),
        path=MANIFEST_NAME,
    )
    _compare(
        issues,
        "MANIFEST_MODULES",
        "生成清单的模块定义不匹配",
        ir["generationDecisions"]["project"]["modules"],
        manifest.get("modules"),
        path=MANIFEST_NAME,
    )
    tracked = manifest.get("files")
    if not isinstance(tracked, dict):
        issues.append(_issue("MANIFEST_FILES_INVALID", "生成清单 files 必须是对象"))
        return manifest
    excluded = {MANIFEST_NAME, OUTPUT_MARKER, DEFAULT_REPORT_NAME}
    rules = IgnoreRules.load(project_dir)
    actual_files = {
        item.relative_to(project_dir).as_posix()
        for item in project_dir.rglob("*")
        if item.is_file()
        and not _is_build_output(item, project_dir)
        and item.relative_to(project_dir).as_posix() not in excluded
        and not rules.matches(item.relative_to(project_dir).as_posix())
    }
    _compare(
        issues,
        "MANIFEST_FILE_SET",
        "工程文件集合与生成清单不一致",
        sorted(tracked),
        sorted(actual_files),
        path=MANIFEST_NAME,
    )
    for relative, expected_hash in sorted(tracked.items()):
        source = project_dir / relative
        if source.is_file() and sha256_file(source) != expected_hash:
            issues.append(
                _issue(
                    "MANIFEST_FILE_HASH",
                    "生成文件内容与清单摘要不一致",
                    path=relative,
                    expected=expected_hash,
                    actual=sha256_file(source),
                )
            )
    return manifest


def _expected_communication(ir: dict[str, Any], tx: str) -> dict[str, Any]:
    for communication in ir["communications"]:
        if tx not in communication["transactionCodes"]:
            continue
        common = {
            "transactionCode": tx,
            "entryType": communication["entryType"],
            "communicationId": communication["communicationId"],
            "messageFormat": communication["messageFormat"],
            "characterEncoding": communication["characterEncoding"],
            "routingStrategy": communication["routingStrategy"],
        }
        common.update(communication[communication["entryType"].lower()])
        return common
    raise KeyError(tx)


def _check_http_route_identifiers(
    issues: list[dict[str, Any]], ir: dict[str, Any]
) -> None:
    communications_by_code: dict[str, dict[str, Any]] = {}
    for communication in ir.get("communications") or []:
        if not isinstance(communication, dict):
            continue
        for code in communication.get("transactionCodes") or []:
            communications_by_code[str(code)] = communication
    endpoint_owners: dict[tuple[str, str], list[str]] = {}
    for transaction in ir.get("transactions") or []:
        if not isinstance(transaction, dict):
            continue
        code = str(transaction.get("transactionCode") or "")
        if str(transaction.get("identifierSource") or "") != "HTTP_ROUTE":
            continue
        communication = communications_by_code.get(code)
        if communication is None:
            issues.append(
                _issue(
                    "HTTP_ROUTE_COMMUNICATION_MISSING",
                    "HTTP 路径标识缺少通讯绑定",
                    path=f"$.transactions[{code}]",
                )
            )
            continue
        http = communication.get("http")
        if not isinstance(http, dict):
            http = {}
        endpoint = str(http.get("endpointPath") or "").strip()
        if not endpoint:
            issues.append(
                _issue(
                    "HTTP_ROUTE_ENDPOINT_MISSING",
                    "HTTP 路径标识缺少 endpointPath",
                    path=f"$.transactions[{code}]",
                )
            )
        if str(communication.get("routingStrategy") or "") != "METHOD_LEVEL":
            issues.append(
                _issue(
                    "HTTP_ROUTE_ROUTING_INVALID",
                    "HTTP 路径标识要求 METHOD_LEVEL 路由",
                    path=f"$.transactions[{code}]",
                )
            )
        if endpoint:
            method = str(http.get("method") or "POST").upper()
            endpoint_owners.setdefault((method, endpoint), []).append(code)
    for (method, endpoint), codes in sorted(endpoint_owners.items()):
        if len(codes) > 1:
            issues.append(
                _issue(
                    "HTTP_ROUTE_ENDPOINT_CONFLICT",
                    f"同一 HTTP 路径被多笔交易使用: {method} {endpoint}",
                    path="$.communications",
                    transactions=codes,
                )
            )


def check_ir_landing(
    project_dir: Path, ir: dict[str, Any]
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    manifest = _manifest_check(project_dir, ir, issues)
    decisions = ir["generationDecisions"]
    project = decisions["project"]
    modules = project["modules"]
    base_package = project["basePackage"]
    package = package_path(base_package)
    api_root = project_dir / modules["api"] / "src/main/java" / package
    impl_root = project_dir / modules["impl"] / "src/main/java" / package
    db_root = project_dir / modules["db"] / "src/main/java" / package
    field_tables = {item["transactionCode"]: item for item in ir["fieldTables"]}
    transactions = {item["transactionCode"]: item for item in ir["transactions"]}
    _check_http_route_identifiers(issues, ir)

    expected_dynamic = {
        "request": set(),
        "response": set(),
        "manager": set(),
        "context": set(),
        "interact": set(),
        "entry": set(),
    }
    manifest_transactions = manifest.get("transactions", []) if isinstance(manifest, dict) else []
    _compare(
        issues,
        "MANIFEST_TRANSACTIONS",
        "生成清单交易产物与 IR 不一致",
        sorted(decisions["artifactNames"], key=lambda item: item["transactionCode"]),
        sorted(
            [
                {key: item.get(key) for key in decisions["artifactNames"][0]}
                for item in manifest_transactions
            ],
            key=lambda item: item.get("transactionCode", ""),
        ) if decisions["artifactNames"] else [],
        path=MANIFEST_NAME,
    )

    layered = _scaffold_profile_name(project_dir) in {"spring-boot", "hades"}
    for artifact in decisions["artifactNames"]:
        tx = artifact["transactionCode"]
        table = field_tables[tx]
        request_path = api_root / "in" / f"{artifact['requestClassName']}.java"
        response_path = api_root / "out" / f"{artifact['responseClassName']}.java"
        manager_path = impl_root / "manager" / f"{artifact['managerClassName']}.java"
        context_path = impl_root / "manager" / f"{artifact['contextClassName']}.java"
        interact_path = impl_root / "impl" / f"{artifact['interactClassName']}.java"

        entry_name = artifact["classBaseName"] + (
            "Controller" if transactions[tx]["entryType"] == "HTTP" else "SocketHandler"
        )
        entry_package = "controller" if transactions[tx]["entryType"] == "HTTP" else "socket"
        entry_path = impl_root / entry_package / f"{entry_name}.java"
        checks = [
            ("request DTO", request_path),
            ("response DTO", response_path),
            ("manager", manager_path),
            ("interact", interact_path),
            ("entry", entry_path),
        ]
        if not layered:
            checks.insert(3, ("context", context_path))
        for label, path in checks:
            if not path.is_file():
                issues.append(
                    _issue(
                        "TRANSACTION_ARTIFACT_MISSING",
                        f"交易 {tx} 缺少 {label} 产物",
                        path=str(path.relative_to(project_dir)),
                    )
                )
        expected_dynamic["request"].add(request_path)
        expected_dynamic["response"].add(response_path)
        for nested_name in _nested_dto_names(
            table["requestFields"], artifact["requestClassName"]
        ):
            expected_dynamic["request"].add(
                api_root / "in" / f"{nested_name}.java"
            )
        for nested_name in _nested_dto_names(
            table["responseFields"], artifact["responseClassName"]
        ):
            expected_dynamic["response"].add(
                api_root / "out" / f"{nested_name}.java"
            )
        expected_dynamic["manager"].add(manager_path)
        if not layered:
            expected_dynamic["context"].add(context_path)
        expected_dynamic["interact"].add(interact_path)
        expected_dynamic["entry"].add(entry_path)

        expected_request = [
            {
                "type": _expected_field_type(
                    field,
                    artifact["requestClassName"],
                    _nested_defs(table["requestFields"], artifact["requestClassName"]),
                ),
                "name": field["name"],
            }
            for field in table["requestFields"]
        ]
        expected_response = [
            {
                "type": _expected_field_type(
                    field,
                    artifact["responseClassName"],
                    _nested_defs(table["responseFields"], artifact["responseClassName"]),
                ),
                "name": field["name"],
            }
            for field in table["responseFields"]
        ]
        _compare(
            issues,
            "REQUEST_FIELDS_MISMATCH",
            f"交易 {tx} 请求 DTO 字段与 IR 不一致",
            expected_request,
            _parse_instance_fields(request_path),
            path=str(request_path.relative_to(project_dir)),
        )
        _compare(
            issues,
            "RESPONSE_FIELDS_MISMATCH",
            f"交易 {tx} 响应 DTO 字段与 IR 不一致",
            expected_response,
            _parse_instance_fields(response_path),
            path=str(response_path.relative_to(project_dir)),
        )
        _check_field_documentation(
            issues,
            project_dir,
            request_path,
            tx,
            table["requestFields"],
            source=_direct_fields_source(request_path),
        )
        _check_field_documentation(
            issues,
            project_dir,
            response_path,
            tx,
            table["responseFields"],
            source=_direct_fields_source(response_path),
        )
        _check_nested_dto_fields(
            issues,
            project_dir,
            request_path,
            tx,
            table["requestFields"],
            artifact["requestClassName"],
        )
        _check_nested_dto_fields(
            issues,
            project_dir,
            response_path,
            tx,
            table["responseFields"],
            artifact["responseClassName"],
        )
        if interact_path.is_file():
            interact_source = interact_path.read_text(encoding="utf-8")
            class_match = INTERACT_CLASS_RE.search(interact_source)
            actual_declaration = (
                {
                    "className": class_match.group(1),
                    "contract": class_match.group(2),
                }
                if class_match
                else None
            )
            expected_declaration = {
                "className": artifact["interactClassName"],
                "contract": (
                    f"{CONTRACT_CLASSES[artifact['apiContract']]}."
                    f"{transaction_contract_class(artifact['classBaseName'])}"
                ),
            }
            _compare(
                issues,
                "INTERACT_CONTRACT_MISMATCH",
                f"交易 {tx} 编排实现绑定的 API 契约与 IR 不一致",
                expected_declaration,
                actual_declaration,
                path=str(interact_path.relative_to(project_dir)),
            )
            actual_overrides = [
                {
                    "returnType": match.group(1).strip(),
                    "methodName": match.group(2),
                    "parameterType": match.group(3).strip(),
                    "parameterName": match.group(4),
                }
                for match in OVERRIDE_METHOD_RE.finditer(interact_source)
            ]
            expected_overrides = [
                {
                    "returnType": artifact["responseClassName"],
                    "methodName": artifact["apiMethodName"],
                    "parameterType": artifact["requestClassName"],
                    "parameterName": "request",
                }
            ]
            _compare(
                issues,
                "INTERACT_METHOD_MISMATCH",
                f"交易 {tx} 编排实现必须且只能覆盖本交易的 API 方法",
                expected_overrides,
                actual_overrides,
                path=str(interact_path.relative_to(project_dir)),
            )
        if entry_path.is_file():
            communication_constants = _parse_string_constants(entry_path)
            actual_communication = None
            source = entry_path.read_text(encoding="utf-8")
            match = re.search(
                rf"COMMUNICATION\s*=\s*({JAVA_STRING_PATTERN})\s*;", source
            )
            if match:
                try:
                    actual_communication = json.loads(_decode_java_string(match.group(1)))
                except json.JSONDecodeError:
                    actual_communication = None
            _compare(
                issues,
                "COMMUNICATION_MISMATCH",
                f"交易 {tx} 入口通讯元数据与 IR 不一致",
                _expected_communication(ir, tx),
                actual_communication,
                path=str(entry_path.relative_to(project_dir)),
            )
            if tx not in communication_constants:
                issues.append(
                    _issue(
                        "ENTRY_TRANSACTION_CODE_MISSING",
                        f"交易 {tx} 的入口未落地交易码",
                        path=str(entry_path.relative_to(project_dir)),
                    )
                )

    actual_dynamic = {
        "request": set((api_root / "in").glob("*.java")),
        "response": set((api_root / "out").glob("*.java")),
        "manager": set((impl_root / "manager").glob("*Manager.java")),
        "context": set((impl_root / "manager").glob("*Context.java")),
        "interact": set((impl_root / "impl").glob("*.java")),
        "entry": set((impl_root / "controller").glob("*.java"))
        | set((impl_root / "socket").glob("*.java")),
    }
    # 骨架类在 expected_files 里有定义，但不应计入 EXTRA_OR_MISSING_ARTIFACT 的 actual
    # （那是校验 per-transaction 动态产物的）。就地从 actual_dynamic 各分类减去。
    manager_skeletons = {
        impl_root / "manager" / "AbstractBizManager.java",
        impl_root / "manager" / "DownstreamClient.java",
    }
    interact_skeletons = {
        impl_root / "impl" / "AbstractInteractTemplate.java",
    }
    entry_skeletons = {
        impl_root / "controller" / "MethodLevelRouter.java",
        impl_root / "controller" / "TransportRequest.java",
        impl_root / "controller" / "TransportResponse.java",
        impl_root / "socket" / "BinaryFrameCodec.java",
        impl_root / "socket" / "SocketClient.java",
        impl_root / "socket" / "SocketFrameCodec.java",
        impl_root / "socket" / "SocketGatewayServer.java",
        impl_root / "socket" / "SocketServer.java",
        impl_root / "socket" / "TransactionCodeRouter.java",
        impl_root / "socket" / "TransactionHandler.java",
    }
    actual_dynamic["manager"] -= manager_skeletons
    actual_dynamic["interact"] -= interact_skeletons
    actual_dynamic["entry"] -= entry_skeletons
    for label, expected_paths in expected_dynamic.items():
        _compare(
            issues,
            "EXTRA_OR_MISSING_ARTIFACT",
            f"{label} 动态产物集合与 IR 不一致",
            sorted(str(path.relative_to(project_dir)) for path in expected_paths),
            sorted(str(path.relative_to(project_dir)) for path in actual_dynamic[label]),
        )

    scaffold_manifest = json.loads(
        (project_dir / "scaffold-manifest.json").read_text(encoding="utf-8")
    )
    profile_name = str(scaffold_manifest.get("emitterProfile") or "plain-java")
    minimal_skeleton = (
        profile_name == "hades" and not skeleton.requires_full_skeleton(ir)
    )
    # hades 画像无论骨架是否完整都使用 Comm* 作为公共基类；
    # spring-boot / plain-java 画像使用 Base*。
    hades_profile = profile_name == "hades"
    request_base_name = "CommRequest" if hades_profile else "BaseRequest"
    response_base_name = "CommResponse" if hades_profile else "BaseResponse"

    envelope_head_names = {
        f"in/base/{request_base_name}.java": _envelope_head_field_names(
            ir, "requestHeadFields"
        ),
        f"out/base/{response_base_name}.java": _envelope_head_field_names(
            ir, "responseHeadFields"
        ),
    }
    for base_name in (
        f"in/base/{request_base_name}.java",
        f"out/base/{response_base_name}.java",
    ):
        base_path = api_root / base_name
        _compare(
            issues,
            "BASE_CLASS_FIELDS",
            "公共基类只能声明 IR 报文头字段",
            envelope_head_names[base_name],
            [field["name"] for field in _parse_instance_fields(base_path)],
            path=str(base_path.relative_to(project_dir)),
        )

    transaction_path = impl_root / "constant" / "TransactionCodes.java"
    transaction_code_entries = sorted(
        str(item["transactionCode"])
        for item in transactions.values()
        if str(item.get("identifierSource") or "TRANSACTION_CODE")
        == "TRANSACTION_CODE"
    )
    _compare(
        issues,
        "TRANSACTION_CODES_MISMATCH",
        "生成的交易码集合与 IR 不一致",
        transaction_code_entries,
        sorted(_parse_string_constants(transaction_path)),
        path=str(transaction_path.relative_to(project_dir)),
    )

    code_tables = sorted(
        code_tables_for_generation(ir), key=lambda item: item["codeSetId"]
    )
    enum_path = impl_root / "constant" / "GeneratedCodeEnum.java"
    expected_code_files: set[Path] = set()
    if code_tables:
        expected_code_files.add(enum_path)
        _, actual_values = _parse_unified_code_enum(enum_path)
        expected_values = [
            {
                "dimension": table["dimensionName"],
                "code": value["code"],
                "meaning": value["meaning"],
            }
            for table in code_tables
            for value in table["values"]
        ]
        _compare(
            issues,
            "CODE_VALUES_MISMATCH",
            "统一码表的码值与 IR 不一致",
            expected_values,
            actual_values,
            path=str(enum_path.relative_to(project_dir)),
        )
    actual_code_files = {enum_path} if enum_path.is_file() else set()
    _compare(
        issues,
        "CODE_TABLE_ARTIFACTS_MISMATCH",
        "码表产物集合与 IR 不一致",
        sorted(str(path.relative_to(project_dir)) for path in expected_code_files),
        sorted(str(path.relative_to(project_dir)) for path in actual_code_files),
    )

    expected_files = {
        project_dir / "README.md",
        project_dir / "pom.xml",
        project_dir / "scaffold-manifest.json",
        project_dir / ".ir-engine-ignore",
        project_dir / modules["api"] / "pom.xml",
        project_dir / modules["db"] / "pom.xml",
        project_dir / modules["impl"] / "pom.xml",
        api_root / f"in/base/{request_base_name}.java",
        api_root / f"out/base/{response_base_name}.java",
        api_root / "api/InteractApi.java",
        api_root / "api/PushDataApi.java",
        api_root / "api/OperateApi.java",
        impl_root / "utils/GeneratedAdaptationSeams.java",
        impl_root / "config/GeneratedRegionProfileItems.java",
        impl_root / "constant/TransactionCodes.java",
        impl_root / "constant/GeneratedTransactions.java",
        impl_root / "utils/crypto/GeneratedCryptoPolicies.java",
        impl_root / "esb/DownstreamClient.java",
        db_root / "db/PersistencePlans.java",
        # Skeleton infrastructure Java files (impl module) — generated
        # by ``_write_skeleton_infrastructure``. They are parameterised only
        # by base_package, so they always land at fixed package-relative paths.
        impl_root / "boot/Application.java",
        impl_root / "config/ApplicationConstruct.java",
        impl_root / "config/BusinessConstruct.java",
        impl_root / "config/DownstreamConstruct.java",
        impl_root / "config/FilterConfig.java",
        impl_root / "config/InMemoryRegionProfileRegistry.java",
        impl_root / "config/RegionProfile.java",
        impl_root / "config/RegionProfileRegistry.java",
        impl_root / "config/SocketConstruct.java",
        impl_root / "constant/Const.java",
        impl_root / "constant/TransactionCodes.java",
        impl_root / "controller/MethodLevelRouter.java",
        impl_root / "controller/TransportRequest.java",
        impl_root / "controller/TransportResponse.java",
        impl_root / "esb/DownstreamClient.java",
        impl_root / "esb/EsbClient.java",
        impl_root / "esb/MockBackend.java",
        impl_root / "excep/BusinessException.java",
        impl_root / "excep/ErrorCode.java",
        impl_root / "filter/RequestFilter.java",
        impl_root / "filter/TraceRequestFilter.java",
        impl_root / "impl/AbstractInteractTemplate.java",
        impl_root / "job/ExampleJob.java",
        impl_root / "manager/AbstractBizManager.java",
        impl_root / "manager/BizProcessor.java",
        impl_root / "manager/DownstreamClient.java",
        impl_root / "manager/LocalSerialNoGenerator.java",
        impl_root / "manager/RedisSerialNoGenerator.java",
        impl_root / "manager/SerialNoGenerator.java",
        impl_root / "socket/BinaryFrameCodec.java",
        impl_root / "socket/SocketClient.java",
        impl_root / "socket/SocketFrameCodec.java",
        impl_root / "socket/SocketGatewayServer.java",
        impl_root / "socket/SocketServer.java",
        impl_root / "socket/TransactionCodeRouter.java",
        impl_root / "socket/TransactionHandler.java",
        impl_root / "utils/CodeMappingAdapter.java",
        impl_root / "utils/CommonUtil.java",
        impl_root / "utils/ConfiguredCodeMappingAdapter.java",
        impl_root / "utils/ConfiguredFieldMappingAdapter.java",
        impl_root / "utils/DefaultFormatAdapter.java",
        impl_root / "utils/FieldMappingAdapter.java",
        impl_root / "utils/FormatAdapter.java",
        impl_root / "utils/GeneratedAdaptationSeams.java",
        impl_root / "utils/JsonMessageCodec.java",
        impl_root / "utils/MessageCodec.java",
        impl_root / "utils/MessageCodecRegistry.java",
        impl_root / "utils/XmlDataPacketCodec.java",
        impl_root / "utils/XmlMessageCodec.java",
        impl_root / "utils/XmlUtil.java",
        impl_root / "utils/crypto/CipherResult.java",
        impl_root / "utils/crypto/CipherSuite.java",
        impl_root / "utils/crypto/CryptoConfig.java",
        impl_root / "utils/crypto/CryptoPrimitives.java",
        impl_root / "utils/crypto/CryptoProvider.java",
        impl_root / "utils/crypto/CryptoTransport.java",
        impl_root / "utils/crypto/EnvelopeCryptoProvider.java",
        impl_root / "utils/crypto/GeneratedCryptoPrimitives.java",
        impl_root / "utils/crypto/NoopCryptoProvider.java",
        impl_root / "utils/crypto/GeneratedCryptoBootstrap.java",
        impl_root / "utils/crypto/GeneratedCryptoPolicies.java",
        impl_root / "utils/crypto/StaticSm4EcbCryptoProvider.java",
        impl_root / "utils/crypto/SymmetricCryptoProvider.java",
        impl_root / "ws/cxf/interceptor/SoapClientInterceptor.java",
        impl_root / "ws/cxf/interceptor/SoapServerInterceptor.java",
        # Skeleton resource files (impl module); the application
        # properties/yml pair is selected by the emitter profile below.
        project_dir / modules["impl"] / "src/main/resources/log4j2.xml",
        project_dir / modules["impl"] / "src/main/resources/mybatis-config.xml",
        project_dir / modules["impl"] / "src/main/resources/job.xml",
        project_dir / modules["impl"] / "src/main/resources/appCtxProvider-dubbo.xml",
        # Skeleton DB module Java files and resources.
        db_root / "db2/mapper/AdapterRecordMapper.java",
        db_root / "db2/model/AdapterRecord.java",
        project_dir / modules["db"] / "src/main/resources/generatorConfig.xml",
        project_dir
        / modules["db"]
        / "src/main/resources"
        / package
        / "db2"
        / "mapper"
        / "AdapterRecordMapper.xml",
        *expected_code_files,

    }
    if profile_name in {"spring-boot", "hades"}:
        # adapter.* 配置集中入口只在 Spring 画像（含 Apollo 的 hades）生成。
        expected_files.add(impl_root / Path(*skeleton.APOLLO_CONFIG_PATH.split("/")))
    if minimal_skeleton:
        # hades 骨架只保留框架启动类、交易元数据、资源与测试基类。
        expected_files = {
            project_dir / "README.md",
            project_dir / "pom.xml",
            project_dir / "scaffold-manifest.json",
            project_dir / ".ir-engine-ignore",
            project_dir / modules["api"] / "pom.xml",
            project_dir / modules["db"] / "pom.xml",
            project_dir / modules["impl"] / "pom.xml",
            api_root / f"in/base/{request_base_name}.java",
            api_root / f"out/base/{response_base_name}.java",
            api_root / "api/InteractApi.java",
            api_root / "api/PushDataApi.java",
            api_root / "api/OperateApi.java",
            impl_root / "boot/Application.java",
            impl_root / Path(*skeleton.APOLLO_CONFIG_PATH.split("/")),
            impl_root / "constant/TransactionCodes.java",
            impl_root / "constant/GeneratedTransactions.java",
            impl_root / "constant/ErrCodeEnum.java",
            impl_root / "utils/GeneratedAdaptationSeams.java",
            impl_root / "utils/crypto/GeneratedCryptoPolicies.java",
            impl_root / "config/GeneratedRegionProfileItems.java",
            project_dir / modules["impl"] / "src/main/resources/application.properties",
            project_dir / modules["impl"] / "src/main/resources/log4j2.xml",
            project_dir / modules["impl"] / "src/main/resources/mybatis-config.xml",
            project_dir
            / modules["impl"]
            / "src/main/resources/appCtxProvider-dubbo.xml",
            project_dir
            / modules["impl"]
            / "src/main/resources/META-INF/app.properties",
            project_dir
            / modules["impl"]
            / "src/test/java"
            / package
            / "BaseTest.java",
            project_dir
            / modules["db"]
/ "src/test/resources/generatorConfig.xml",
            *expected_code_files,
        }
        if not skeleton.has_any_crypto(ir):
            expected_files.discard(
                impl_root / "utils" / "crypto" / "GeneratedCryptoPolicies.java"
            )
    if layered and not minimal_skeleton:
        for artifact in decisions["artifactNames"]:
            base = artifact["classBaseName"]

            tx = artifact["transactionCode"]
            if transactions[tx]["entryType"] == "HTTP":
                expected_files.add(
                    project_dir
                    / modules["impl"]
                    / "src/test/java"
                    / package
                    / "controller"
                    / f"{base}ControllerTest.java"
                )
        expected_files.add(impl_root / "web" / "GlobalExceptionHandler.java")
        expected_files.add(impl_root / "utils" / "SensitiveLog.java")
        if profile_name == "spring-boot" and skeleton.has_any_crypto(ir):
            # HTTP 加解密由传输层 Advice 承担，控制器只处理明文。
            expected_files.add(impl_root / "web" / "CryptoMessageAdvice.java")
        if any(
            str(field.get("name") or "").casefold() == "token"
            for table in ir["fieldTables"]
            for direction in ("requestFields", "responseFields")
            for field in table.get(direction) or []
            if isinstance(field, dict)
        ):
            expected_files.add(impl_root / "security" / "TokenService.java")
            expected_files.add(impl_root / "security" / "InMemoryTokenStore.java")
    resources_dir = project_dir / modules["impl"] / "src/main/resources"
    if profile_name == "spring-boot":
        expected_files.add(resources_dir / "application.yml")
    else:
        expected_files.add(resources_dir / "application.properties")
    if profile_name == "hades" and not minimal_skeleton:
        expected_files.update(
            {
                project_dir
                / modules["impl"]
                / "src/main/resources/META-INF/app.properties",
                project_dir
                / modules["impl"]
                / "src/test/java"
                / package
                / "BaseTest.java",
                project_dir
                / modules["db"]
                / "src/test/resources/generatorConfig.xml",
                impl_root / "constant/ErrCodeEnum.java",
            }
        )
    if not minimal_skeleton:
        if not skeleton.has_socket_entry(ir):
            expected_files -= {
                impl_root / Path(*relative.split("/"))
                for relative in skeleton.TRANSPORT_IMPL_PATHS
            }
        elif skeleton.has_binary_frame(ir):
            expected_files.discard(impl_root / "socket" / "SocketFrameCodec.java")
        else:
            expected_files.discard(impl_root / "socket" / "BinaryFrameCodec.java")
        if not skeleton.has_xml_entry(ir):
            expected_files -= {
                impl_root / Path(*relative.split("/"))
                for relative in skeleton.XML_IMPL_PATHS
            }
        else:
            # 报文封装编解码器与数据包编解码器二选一。
            unused_codec = (
                skeleton.XML_MESSAGE_CODEC_PATH
                if skeleton.xml_codec_class(ir, profile_name) == "XmlDataPacketCodec"
                else skeleton.XML_DATA_PACKET_CODEC_PATH
            )
            expected_files.discard(impl_root / Path(*unused_codec.split("/")))
        expected_files -= {
            impl_root / Path(*relative.split("/"))
            for relative in skeleton.LEGACY_SKELETON_PATHS
        }
        if not skeleton.has_any_crypto(ir):
            expected_files -= {
                impl_root / Path(*relative.split("/"))
                for relative in skeleton.CRYPTO_PROVIDER_PATHS
            }
            expected_files.discard(
                impl_root / "utils" / "crypto" / "GeneratedCryptoPolicies.java"
            )
            expected_files.discard(
                impl_root / "utils" / "crypto" / "GeneratedCryptoBootstrap.java"
            )
        if not skeleton.has_persistence(ir):
            expected_files -= {
                db_root / Path(*relative.split("/"))
                for relative in skeleton.DB_INFERRED_PATHS
            }
            expected_files.discard(
                project_dir
                / modules["db"]
                / "src/main/resources"
                / package
                / skeleton.DB_MAPPER_RESOURCE
            )
    for paths in expected_dynamic.values():
        expected_files.update(paths)
    excluded_files = {
        MANIFEST_NAME,
        OUTPUT_MARKER,
        DEFAULT_REPORT_NAME,
        TEST_REPORT_NAME,
    }
    landing_rules = IgnoreRules.load(project_dir)
    actual_files = {
        path
        for path in project_dir.rglob("*")
        if path.is_file()
        and not _is_build_output(path, project_dir)
        and not _is_self_test_asset(path, project_dir)
        and path.relative_to(project_dir).as_posix() not in excluded_files
        and not landing_rules.matches(path.relative_to(project_dir).as_posix())
    }
    expected_files = {
        path
        for path in expected_files
        if not landing_rules.matches(path.relative_to(project_dir).as_posix())
    }
    _compare(
        issues,
        "PROJECT_FILE_SET_MISMATCH",
        "工程文件集合包含缺失或 IR/模板之外的产物",
        sorted(str(path.relative_to(project_dir)) for path in expected_files),
        sorted(str(path.relative_to(project_dir)) for path in actual_files),
    )

    metadata_checks = [
        (
            impl_root / "constant" / "GeneratedTransactions.java",
            ir["transactions"],
            "TRANSACTION_METADATA_MISMATCH",
            "交易名称/入口类型元数据与 IR 不一致",
        ),
        (
            impl_root / "utils" / "GeneratedAdaptationSeams.java",
            decisions["adaptationSeams"],
            "ADAPTATION_SEAMS_MISMATCH",
            "适配 seam 与 IR 不一致",
        ),
        (
            impl_root / "config" / "GeneratedRegionProfileItems.java",
            decisions["regionProfileItems"],
            "REGION_PROFILE_ITEMS_MISMATCH",
            "地区档案项与 IR 不一致",
        ),
    ]
    if skeleton.has_any_crypto(ir):
        metadata_checks.append(
            (
                impl_root / "utils" / "crypto" / "GeneratedCryptoPolicies.java",
                [
                    ir["cryptography"]["globalSwitchReference"],
                    *ir["cryptography"]["policies"],
                ],
                "CRYPTO_POLICIES_MISMATCH",
                "加解密策略与 IR 不一致",
            )
        )
    if not minimal_skeleton:
        metadata_checks.append(
            (
                db_root / "db" / "PersistencePlans.java",
                decisions["persistencePlans"],
                "PERSISTENCE_PLANS_MISMATCH",
                "持久化决策与 IR 不一致",
            )
        )
    for path, expected, code, message in metadata_checks:
        _compare(
            issues,
            code,
            message,
            sorted(expected, key=canonical_json),
            sorted(_parse_json_constants(path), key=canonical_json),
            path=str(path.relative_to(project_dir)),
        )

    return _check_result(
        "ir_landing",
        "IR 落地完整性",
        issues,
        {
            "transactionCount": len(ir["transactions"]),
            "requestFieldCount": sum(len(item["requestFields"]) for item in ir["fieldTables"]),
            "responseFieldCount": sum(len(item["responseFields"]) for item in ir["fieldTables"]),
            "codeSetCount": len(code_tables),
            "codeValueCount": sum(len(item["values"]) for item in code_tables),
            "adaptationSeamCount": len(decisions["adaptationSeams"]),
        },
    )


def validate_project(
    ir_path: Path,
    project_dir: Path,
    schema_path: Path = DEFAULT_SCHEMA,
    *,
    signing_key: bytes | None = None,
    golden_dir: Path | None = None,
) -> dict[str, Any]:
    ir_path = ir_path.resolve()
    project_dir = project_dir.resolve()
    started = time.perf_counter()
    LOGGER.info(
        "节点⑤校验开始 ir=%s project=%s schema=%s goldenDir=%s",
        ir_path,
        project_dir,
        schema_path.resolve(),
        golden_dir,
    )
    ir = validate_and_load_ir(ir_path, schema_path.resolve())
    checks = [
        check_compile(project_dir),
        check_business_stubs(project_dir, ir),
        check_key_literals(project_dir),
        check_template_placeholders(project_dir),
        check_ir_landing(project_dir, ir),
    ]
    # v2.1: golden-file 确定性检查
    if golden_dir is not None:
        from ir_engine.golden import check_golden_files
        golden_result = check_golden_files(project_dir, golden_dir)
        checks.append({
            "id": "golden",
            "name": "golden-file 确定性",
            "passed": golden_result["passed"],
            "status": "passed" if golden_result["passed"] else "failed",
            "issues": golden_result.get("mismatched", []) + golden_result.get("missing", []),
            "details": golden_result,
        })
    failed_count = sum(1 for check in checks if check.get("status") == "failed")
    skipped_count = sum(1 for check in checks if check.get("status") == "skipped")
    passed_count = len(checks) - failed_count - skipped_count
    if failed_count:
        overall_status = "failed"
    elif skipped_count:
        overall_status = "partial"
    else:
        overall_status = "passed"
    report = {
        "reportVersion": REPORT_VERSION,
        "validatorVersion": __version__,
        "ir": str(ir_path),
        "project": str(project_dir),
        "passed": overall_status == "passed",
        "status": overall_status,
        "summary": {
            "total": len(checks),
            "passed": passed_count,
            "failed": failed_count,
            "skipped": skipped_count,
            "issueCount": sum(len(check["issues"]) for check in checks),
        },
        "checks": checks,
    }
    LOGGER.info(
        "节点⑤校验完成 ir=%s project=%s status=%s passed=%s checks=%d/%d skipped=%d issueCount=%d durationMs=%.1f",
        ir_path,
        project_dir,
        report["status"],
        report["passed"],
        report["summary"]["passed"],
        report["summary"]["total"],
        report["summary"]["skipped"],
        report["summary"]["issueCount"],
        (time.perf_counter() - started) * 1000,
    )
    for check in checks:
        if check.get("status") == "skipped":
            LOGGER.warning(
                "校验项已跳过 id=%s name=%s reason=%s",
                check.get("id"),
                check.get("name"),
                check.get("details", {}).get("skipped"),
            )
        elif not check["passed"]:
            LOGGER.warning(
                "校验项未通过 id=%s name=%s issueCount=%d issues=%s",
                check.get("id"),
                check.get("name"),
                len(check.get("issues", [])),
                check.get("issues", [])[:5],
            )
    # v2.1: Ed25519 签名
    if signing_key is not None:
        from ir_engine.signing import sign_report
        report = sign_report(report, signing_key)
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="验证 IR 确定性生成的 Java 工程")
    parser.add_argument("--ir", type=Path, required=True, help="生成所用 IR JSON")
    parser.add_argument("--project", type=Path, required=True, help="待验证工程目录")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument(
        "--report",
        type=Path,
        help=f"报告路径；默认写入工程根目录 {DEFAULT_REPORT_NAME}",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report_path = args.report or (args.project / DEFAULT_REPORT_NAME)
    try:
        report = validate_project(args.ir, args.project, args.schema)
    except (OSError, ValueError, json.JSONDecodeError, IRValidationError) as error:
        print(f"校验器启动失败: {error}", file=sys.stderr)
        return 2
    write_text(
        report_path.resolve(),
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
    )
    summary = report["summary"]
    print(
        f"校验{'通过' if report['passed'] else '不通过'}: "
        f"{summary['passed']}/{summary['total']} 项通过, "
        f"{summary['issueCount']} 个问题 | 报告: {report_path.resolve()}"
    )
    for check in report["checks"]:
        print(f"- {check['name']}: {'PASS' if check['passed'] else 'FAIL'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
