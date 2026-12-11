"""Render ``TEST-REPORT.md`` for a generated project.

The report is shipped next to the generated code and answers, in one page:
how many modules/files/lines were generated, which transactions and DTOs
exist, how many normal and exception self-test cases the project carries, and
how those cases executed.

The report is explicitly marked as AI generated.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from ir_engine import skeleton
from ir_engine.selftest import TEST_REPORT_NAME  # noqa: F401  (re-exported)

AI_BANNER = (
    "> **AI 生成声明**：本报告由 AI（DeepSeek-V4.1-Flash）在代码生成阶段"
    "根据工程实际文件、IR 与自检用例执行结果自动编写，"
    "用于交付参考，正式发布前须由测试人员复核。"
)

_IGNORED_PARTS = {"target", "node_modules", ".git", ".idea"}

#: 生成元数据与报告自身不计入统计，保证同一工程重复生成的数字稳定。
_BOOKKEEPING_NAMES = {
    TEST_REPORT_NAME,
    "generation-manifest.json",
    ".ir-engine-output",
}


def _is_counted(path: Path, project_dir: Path) -> bool:
    relative = path.relative_to(project_dir)
    return (
        path.name not in _BOOKKEEPING_NAMES
        and not any(part in _IGNORED_PARTS for part in relative.parts)
    )


def _line_count(path: Path) -> int:
    try:
        return len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return 0


def _collect_stats(
    project_dir: Path, modules: dict[str, str]
) -> dict[str, Any]:
    files = [
        path
        for path in project_dir.rglob("*")
        if path.is_file()
        and path.name != TEST_REPORT_NAME
        and _is_counted(path, project_dir)
    ]
    per_module: list[dict[str, Any]] = []
    assigned: set[Path] = set()
    for name, directory in modules.items():
        module_root = project_dir / directory
        module_files = [
            path for path in files if module_root in path.parents
        ]
        assigned.update(module_files)
        java_files = [path for path in module_files if path.suffix == ".java"]
        per_module.append(
            {
                "name": name,
                "directory": directory,
                "files": len(module_files),
                "javaFiles": len(java_files),
                "javaLines": sum(_line_count(path) for path in java_files),
            }
        )
    root_files = [path for path in files if path not in assigned]
    root_java = [path for path in root_files if path.suffix == ".java"]
    per_module.append(
        {
            "name": "根目录",
            "directory": ".",
            "files": len(root_files),
            "javaFiles": len(root_java),
            "javaLines": sum(_line_count(path) for path in root_java),
        }
    )
    main_java = [
        path
        for path in files
        if path.suffix == ".java" and "src/main/java" in path.as_posix()
    ]
    test_java = [
        path
        for path in files
        if path.suffix == ".java" and "src/test/java" in path.as_posix()
    ]
    return {
        "modules": per_module,
        "totalFiles": len(files),
        "totalJava": len(main_java) + len(test_java),
        "mainJava": len(main_java),
        "mainJavaLines": sum(_line_count(path) for path in main_java),
        "testJava": len(test_java),
        "testJavaLines": sum(_line_count(path) for path in test_java),
        "poms": len([path for path in files if path.name == "pom.xml"]),
    }


def _transaction_rows(
    ir: dict[str, Any], manifest: dict[str, Any]
) -> list[tuple[str, str, str, str, str, str]]:
    names = {
        str(item.get("transactionCode") or ""): str(
            item.get("transactionName") or ""
        )
        for item in ir.get("transactions") or []
    }
    rows: list[tuple[str, str, str, str, str, str]] = []
    for item in manifest.get("transactions") or []:
        code = str(item.get("transactionCode") or "")
        rows.append(
            (
                code,
                names.get(code) or "-",
                str(item.get("requestClassName") or "-"),
                str(item.get("responseClassName") or "-"),
                str(len(item.get("requestFields") or [])),
                str(len(item.get("responseFields") or [])),
            )
        )
    return rows


def _case_table(
    cases: list[dict[str, str]], execution: dict[str, Any] | None
) -> list[str]:
    results = {
        item.get("id"): item
        for item in (execution or {}).get("cases") or []
    }
    lines = [
        "| 编号 | 类型 | 用例 | 执行结果 |",
        "| --- | --- | --- | --- |",
    ]
    for case in cases:
        result = results.get(case["id"])
        if execution and execution.get("executed"):
            state = "PASS" if result and result.get("result") == "PASS" else (
                "FAIL" if result else "未执行"
            )
        else:
            state = "未执行"
        kind = "正常" if case.get("kind") == "normal" else "异常"
        lines.append(
            f"| {case['id']} | {kind} | {case['name']} | {state} |"
        )
    return lines


def render_test_report(
    project_dir: Path,
    ir: dict[str, Any],
    profile_name: str,
    manifest: dict[str, Any],
    cases: list[dict[str, str]],
    execution: dict[str, Any] | None,
    *,
    generated_at: dt.datetime | None = None,
) -> str:
    project = ir["generationDecisions"]["project"]
    stats = _collect_stats(project_dir, project["modules"])
    normal = [case for case in cases if case.get("kind") == "normal"]
    exception = [case for case in cases if case.get("kind") != "normal"]
    generated_at = generated_at or dt.datetime.now()
    executed = bool(execution and execution.get("executed"))
    results = (execution or {}).get("cases") or []
    passed = len([item for item in results if item.get("result") == "PASS"])
    failed = len([item for item in results if item.get("result") == "FAIL"])

    lines: list[str] = [
        "# 生成物测试报告",
        "",
        AI_BANNER,
        "",
        "## 1. 生成概览",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        f"| 生成时间 | {generated_at.strftime('%Y-%m-%d %H:%M:%S')} |",
        f"| 生成器版本 | {manifest.get('generatorVersion', '-')} |",
        f"| 模板包版本 | {manifest.get('templatePackVersion', '-')} |",
        f"| Emitter Profile | {profile_name} |",
        f"| 基础包 | {project['basePackage']} |",
        f"| 模块数 | {len(project['modules'])} |",
        f"| 文件总数 | {stats['totalFiles']} |",
        f"| Java 文件（主代码 / 测试） | {stats['mainJava']} / {stats['testJava']} |",
        f"| Java 代码行（主代码 / 测试） | {stats['mainJavaLines']:,} / {stats['testJavaLines']:,} |",
        f"| Maven pom 数 | {stats['poms']} |",
        f"| 报文格式 | {_message_format(ir)} |",
        f"| 入口类型 | {_entry_types(ir)} |",
        "",
        "> 文件与代码量统计不含本报告、`generation-manifest.json` 等生成元数据。",
        "",
        "## 2. 模块与代码量",
        "",
        "| 模块 | 目录 | 文件数 | Java 文件 | Java 行数 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in stats["modules"]:
        lines.append(
            f"| {item['name']} | {item['directory']} | {item['files']} | "
            f"{item['javaFiles']} | {item['javaLines']:,} |"
        )
    lines += [
        "",
        "## 3. 接口与交易",
        "",
        "| 交易码 | 交易名称 | 请求 DTO | 应答 DTO | 请求字段数 | 应答字段数 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in _transaction_rows(ir, manifest):
        lines.append("| " + " | ".join(row) + " |")
    lines += [
        "",
        "## 4. 用例统计",
        "",
        f"- 正常用例：**{len(normal)}** 条",
        f"- 异常用例：**{len(exception)}** 条",
        f"- 合计：**{len(cases)}** 条（源码：`{project['modules']['impl']}"
        f"/src/test/java/**/selftest/AdapterSelfTest.java`，无 JUnit 依赖）",
        "",
    ]
    if not cases:
        lines += [
            "> 当前报文格式（{}）的编解码器为占位实现，未生成可执行自检用例；"
            "XML 报文工程会生成正常往返与异常报文用例。".format(_message_format(ir)),
            "",
        ]
    lines += [
        "## 5. 用例清单与执行结果",
        "",
    ]
    lines += _case_table(cases, execution)
    lines += ["", "## 6. 执行情况", ""]
    if executed:
        rate = f"{passed / (passed + failed) * 100:.1f}%" if passed + failed else "-"
        lines += [
            "- 执行方式：javac 编译 + java 运行自检类（JDK 内置，无外部测试框架）",
            f"- 通过 / 失败：**{passed} / {failed}**，通过率 **{rate}**",
            f"- 退出码：{execution.get('exitCode', '-')}",
        ]
        if failed:
            lines.append("- 失败明细：")
            for item in results:
                if item.get("result") == "FAIL":
                    lines.append(
                        f"  - {item.get('id')} {item.get('name')}：{item.get('detail')}"
                    )
    else:
        reason = (execution or {}).get("reason") or "生成时未请求执行"
        lines += [
            f"- 执行状态：**未执行**（{reason}）",
            "- 补跑方式：`python -m ir_engine.generator --ir <complete-ir.json> "
            "--output <工程目录> --phase emit --run-tests`，或直接编译运行 "
            "`src/test/java/**/selftest/AdapterSelfTest.java`",
        ]
    lines += [
        "",
        "## 7. 已知限制",
        "",
        "- 自检覆盖编解码往返与帧级异常；不含业务规则、数据库与外部系统联调。",
    ]
    if skeleton.has_binary_frame(ir):
        lines.append(
            "- 定长帧的 `EndSign` 已按 IR 常量强制校验；`DataSize` 仍只写入不校验，"
            "由银行侧或联调阶段验证。"
        )
    lines += [
        "",
        "---",
        "",
        AI_BANNER,
        "",
    ]
    return "\n".join(lines)


def _message_format(ir: dict[str, Any]) -> str:
    formats = sorted(
        {
            str(item.get("messageFormat") or "").upper()
            for item in skeleton.communications(ir)
            if item.get("messageFormat")
        }
    )
    return "/".join(formats) if formats else "JSON"


def _entry_types(ir: dict[str, Any]) -> str:
    entries = sorted(
        {
            str(item.get("entryType") or "").upper()
            for item in skeleton.communications(ir)
            if item.get("entryType")
        }
    )
    return "/".join(entries) if entries else "-"
