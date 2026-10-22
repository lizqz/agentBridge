"""Session-scoped services for extending a copied Java project from the web."""

from __future__ import annotations

import copy
import re
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ir_agent.workflow import WorkflowServices
from ir_engine.blueprint_extension import (
    extend_project_copy,
    validate_blueprint_extension,
)
from project_distiller.archive import safe_extract_zip
from project_distiller.contract_io import (
    SKELETON_TEMPLATE_SCHEMA,
    load_json,
    sha256_file,
    write_contract,
)
from project_distiller.generation_blueprint import (
    LAYER_CHECK_SPECS,
    suggest_layer_placement_checks,
    suggest_placement_selections,
    write_generation_blueprint,
)
from project_distiller.models import LAYERS
from project_distiller.service import analyze_project_archive

DEFAULT_TASK_MODE = "使用默认骨架生成新工程"
EXTEND_TASK_MODE = "基于已有 Java 工程新增接口"
TASK_MODE_CHOICES = (DEFAULT_TASK_MODE, EXTEND_TASK_MODE)
PLACEMENT_HEADERS = ["产物角色", "架构层", "目标模块", "目标包名"]
ROLE_LABELS = {
    "API_CONTRACT": "单笔交易 API 契约",
    "REQUEST_DTO": "请求 DTO",
    "RESPONSE_DTO": "响应 DTO",
    "ENTRY_CONTROLLER": "入口 Controller",
    "ORCHESTRATION": "编排实现",
    "BUSINESS_MANAGER": "业务 Manager",
    "BUSINESS_CONTEXT": "业务 Context",
    "LAYER_ANCHOR_ENTRY": "entry 层位置核对",
    "LAYER_ANCHOR_ORCHESTRATION": "orchestration 层位置核对",
    "LAYER_ANCHOR_BUSINESS": "business 层位置核对",
    "LAYER_ANCHOR_ADAPTATION": "adaptation 层位置核对",
    "LAYER_ANCHOR_DOWNSTREAM": "downstream 层位置核对",
    "LAYER_ANCHOR_CONFIG": "config 层位置核对",
    "LAYER_ANCHOR_DB": "db 层位置核对",
}
GENERATION_ROLE_LAYERS = {
    "API_CONTRACT": "entry",
    "REQUEST_DTO": "entry",
    "RESPONSE_DTO": "entry",
    "ENTRY_CONTROLLER": "entry",
    "ORCHESTRATION": "orchestration",
    "BUSINESS_MANAGER": "business",
    "BUSINESS_CONTEXT": "business",
}
LAYER_CHECK_ROLE_LAYERS = dict(LAYER_CHECK_SPECS)
ROLE_LAYERS = {**GENERATION_ROLE_LAYERS, **LAYER_CHECK_ROLE_LAYERS}
JAVA_PACKAGE_RE = re.compile(
    r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*$"
)
COPY_IGNORES = (".git", ".idea", ".gradle", "target", "build", "__MACOSX", ".DS_Store")
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STAGING_ROOT = PROJECT_ROOT / "generated" / "web-runs"


class IntegrationModeError(ValueError):
    """A staged integration request is incomplete or no longer valid."""


class PlacementValidationError(IntegrationModeError):
    """All actionable placement-table problems from one confirmation attempt."""

    def __init__(self, issues: list[str]):
        self.issues = tuple(issues)
        super().__init__("\n".join(f"- {issue}" for issue in issues))


@dataclass
class IntegrationContext:
    context_id: str
    archive_path: Path
    archive_sha256: str
    template_path: Path
    project_name: str
    summary_text: str
    ai_interpretation: str
    placements: list[dict[str, str]]
    confirmed_template_path: Path | None = None
    confirmed: bool = False


_CONTEXTS: dict[str, IntegrationContext] = {}
_CONTEXT_LOCK = threading.Lock()


def analyze_integration_archive(
    archive_path: str | Path,
    *,
    output_root: str | Path,
    llm_callable: Any | None = None,
    analyzer: Callable[..., Any] = analyze_project_archive,
    progress_callback: Callable[[float, str], None] | None = None,
) -> tuple[str, str, str, list[list[str]], str]:
    """Distill one source ZIP and retain only a server-side integration ID."""

    archive = Path(archive_path).expanduser().resolve()
    kwargs: dict[str, Any] = {"output_dir": Path(output_root).resolve()}
    if llm_callable is not None:
        kwargs["llm_callable"] = llm_callable
    if progress_callback is not None:
        kwargs["progress_callback"] = progress_callback
    report = analyzer(archive, **kwargs)
    if not report.template_path:
        raise IntegrationModeError("骨架蒸馏未产出 skeleton-template.v1.json。")
    return register_cached_integration_archive(
        archive,
        report.template_path,
        project_name=report.project_name,
        summary_text=report.summary.display_text(),
        ai_interpretation=report.ai_interpretation,
        progress_callback=progress_callback,
    )


def register_cached_integration_archive(
    archive_path: str | Path,
    template_path: str | Path,
    *,
    project_name: str,
    summary_text: str,
    ai_interpretation: str,
    progress_callback: Callable[[float, str], None] | None = None,
) -> tuple[str, str, str, list[list[str]], str]:
    """Create a fresh integration context from a content-matched cached template."""

    archive = Path(archive_path).expanduser().resolve()
    template_path = Path(template_path).expanduser().resolve()
    template = load_json(template_path)
    archive_sha256 = sha256_file(archive)
    if template["source"]["archiveSha256"] != archive_sha256:
        raise IntegrationModeError("骨架模板的来源摘要与本次上传 ZIP 不一致。")
    placements = suggest_placement_selections(template)
    placements.extend(
        {
            "artifactRole": item["checkId"],
            "layer": item["layer"],
            "module": item["module"],
            "package": item["package"],
            "confirmationStatus": item["confirmationStatus"],
        }
        for item in suggest_layer_placement_checks(template)
    )
    if progress_callback is not None:
        progress_callback(0.99, "正在生成七层模块与包位置建议")
    context_id = uuid4().hex
    context = IntegrationContext(
        context_id=context_id,
        archive_path=archive,
        archive_sha256=archive_sha256,
        template_path=template_path,
        project_name=project_name,
        summary_text=summary_text,
        ai_interpretation=ai_interpretation,
        placements=placements,
    )
    with _CONTEXT_LOCK:
        _CONTEXTS[context_id] = context
    status = (
        f"**骨架理解完成：{project_name}。** {context.summary_text}\n\n"
        "请核对下方七层位置建议和七类实际生成产物；"
        "LAYER_ANCHOR_* 行只核对现有工程位置，不会生成文件。"
    )
    return (
        context_id,
        status,
        ai_interpretation,
        placement_rows(placements),
        str(template_path),
    )


def confirm_integration_placements(
    context_id: str,
    rows: list[list[Any]],
) -> tuple[str, str]:
    """Validate editable placement rows and persist a confirmed template copy."""

    context = get_integration_context(context_id)
    with _CONTEXT_LOCK:
        current = _CONTEXTS.get(context_id)
        if current is not None:
            current.confirmed = False
            current.confirmed_template_path = None
    template = load_json(context.template_path)
    placements = _parse_placement_rows(rows, template)
    confirmed_template = copy.deepcopy(template)
    _apply_layer_placement_checks(confirmed_template, placements)
    _confirm_contract_tree(confirmed_template)
    confirmed_template["readiness"] = {
        "status": "READY",
        "reasons": ["用户已在网页核对骨架模板及七类产物生成位置。"],
        "requiredConfirmations": [],
    }
    confirmed_template["unresolved"] = []
    confirmed_path = write_contract(
        confirmed_template,
        schema_path=SKELETON_TEMPLATE_SCHEMA,
        output_path=context.template_path.parent / "skeleton-template.confirmed.v1.json",
    )
    with _CONTEXT_LOCK:
        current = _CONTEXTS.get(context_id)
        if current is None:
            raise IntegrationModeError("骨架会话已失效，请重新分析 Java 工程。")
        current.placements = placements
        current.confirmed_template_path = confirmed_path
        current.confirmed = True
    return (
        (
            "**已确认全部七层骨架和生成位置。** "
            "现在可以上传接口文档，后续生成只写入工程副本。"
        ),
        context_id,
    )


def placement_rows(placements: list[dict[str, str]]) -> list[list[str]]:
    return [
        [item["artifactRole"], item["layer"], item["module"], item["package"]]
        for item in placements
    ]


def get_integration_context(context_id: str, *, require_confirmed: bool = False) -> IntegrationContext:
    with _CONTEXT_LOCK:
        context = _CONTEXTS.get(context_id)
    if context is None:
        raise IntegrationModeError("骨架会话已失效，请重新上传并分析 Java 工程。")
    if not context.archive_path.is_file() or sha256_file(context.archive_path) != context.archive_sha256:
        raise IntegrationModeError("上传的 Java 工程 ZIP 已丢失或内容发生变化，请重新分析。")
    if require_confirmed and (
        not context.confirmed
        or context.confirmed_template_path is None
        or not context.confirmed_template_path.is_file()
    ):
        raise IntegrationModeError("请先确认骨架模板和七类产物生成位置。")
    return context


def build_extension_workflow_services(
    context_id: str,
    base_services: WorkflowServices,
    *,
    staging_root: str | Path = DEFAULT_STAGING_ROOT,
) -> WorkflowServices:
    """Replace only nodes 4 and 5 while preserving extraction and decision logic."""

    context = get_integration_context(context_id, require_confirmed=True)
    allowed_staging_root = Path(staging_root).expanduser().resolve()

    def generate(
        ir_path: Path,
        output_dir: Path,
        schema_path: Path,
        *,
        clean: bool = False,
    ) -> dict[str, Any]:
        del schema_path, clean
        if (
            not context.archive_path.is_file()
            or sha256_file(context.archive_path) != context.archive_sha256
        ):
            raise IntegrationModeError("原始 Java 工程 ZIP 已丢失或内容发生变化。")
        output = output_dir.resolve()
        run_dir = output.parent.resolve()
        _assert_staging_target(output, run_dir, allowed_staging_root)
        extraction_root = run_dir / "uploaded-project-source"
        if output.exists():
            shutil.rmtree(output)
        if extraction_root.exists():
            shutil.rmtree(extraction_root)
        extracted_project = safe_extract_zip(context.archive_path, extraction_root)
        shutil.copytree(
            extracted_project,
            output,
            ignore=shutil.ignore_patterns(*COPY_IGNORES),
        )
        run_template_path = run_dir / "skeleton-template.confirmed.v1.json"
        shutil.copy2(context.confirmed_template_path, run_template_path)
        blueprint_path = run_dir / "generation-blueprint.v1.json"
        confirmed_placements = [
            {
                **item,
                "confirmationStatus": "CONFIRMED",
                "confirmationSummary": "用户已在网页确认本次生成位置。",
            }
            for item in context.placements
            if item["artifactRole"] in GENERATION_ROLE_LAYERS
        ]
        confirmed_layer_checks = [
            {
                "checkId": item["artifactRole"],
                "layer": item["layer"],
                "module": item["module"],
                "package": item["package"],
                "confirmationStatus": "CONFIRMED",
                "confirmationSummary": "用户已在网页核对该层的模块和包位置。",
            }
            for item in context.placements
            if item["artifactRole"] in LAYER_CHECK_ROLE_LAYERS
        ]
        write_generation_blueprint(
            confirmed_ir_path=ir_path,
            skeleton_template_path=run_template_path,
            placement_selections=confirmed_placements,
            layer_placement_checks=confirmed_layer_checks,
            output_path=blueprint_path,
            template_confirmation_status="CONFIRMED",
        )
        manifest = extend_project_copy(output, ir_path, blueprint_path)
        manifest["generationBlueprintPath"] = str(blueprint_path)
        manifest["confirmedSkeletonTemplatePath"] = str(
            run_template_path
        )
        return manifest

    def validate(
        ir_path: Path,
        project_dir: Path,
        schema_path: Path,
    ) -> dict[str, Any]:
        del schema_path
        blueprint_path = project_dir.resolve().parent / "generation-blueprint.v1.json"
        report = validate_blueprint_extension(project_dir, ir_path, blueprint_path)
        report["generationBlueprintPath"] = str(blueprint_path)
        report["confirmedSkeletonTemplatePath"] = str(
            project_dir.resolve().parent / "skeleton-template.confirmed.v1.json"
        )
        return report

    return WorkflowServices(
        llm_callable=base_services.llm_callable,
        extract=base_services.extract,
        decide=base_services.decide,
        generate=generate,
        validate=validate,
    )


def _parse_placement_rows(
    rows: list[list[Any]], template: dict[str, Any]
) -> list[dict[str, str]]:
    expected_roles = set(ROLE_LAYERS)
    modules = {item["path"] for item in template["modules"]}
    base_package = template["basePackage"]["value"]
    parsed: list[dict[str, str]] = []
    seen: dict[str, int] = {}
    issues: list[str] = []
    for row_number, raw in enumerate(rows or [], start=1):
        if not isinstance(raw, (list, tuple)):
            issues.append(f"第 {row_number} 行格式无效，请删除后重新添加。")
            continue
        if len(raw) != len(PLACEMENT_HEADERS):
            issues.append(
                f"第 {row_number} 行应恰好包含 {len(PLACEMENT_HEADERS)} 列，"
                f"当前为 {len(raw)} 列。"
            )
        values = ["" if value is None else str(value).strip() for value in raw[:4]]
        values.extend([""] * (4 - len(values)))
        role, layer, module, package = values
        row_issues: list[str] = []
        if not any(values):
            row_issues.append("该行为空，请填写或删除")
        if not role:
            row_issues.append("产物/核对角色为空")
        elif role not in expected_roles:
            row_issues.append(f"未知角色 {role}")
        elif role in seen:
            row_issues.append(f"角色 {role} 与第 {seen[role]} 行重复")
        else:
            seen[role] = row_number
        if not layer:
            row_issues.append("架构层为空")
        elif layer not in LAYERS:
            row_issues.append(f"未知架构层 {layer}")
        elif role in ROLE_LAYERS and layer != ROLE_LAYERS[role]:
            row_issues.append(
                f"{role} 应属于 {ROLE_LAYERS[role]} 层，当前为 {layer}"
            )
        if not module:
            row_issues.append("目标模块为空")
        elif module not in modules:
            row_issues.append(f"目标模块 {module} 不存在于已蒸馏的工程中")
        if not package:
            row_issues.append("目标包名为空")
        elif not JAVA_PACKAGE_RE.fullmatch(package):
            row_issues.append(f"目标包名 {package} 不是合法 Java 包名")
        elif not (
            package == base_package or package.startswith(base_package + ".")
        ):
            row_issues.append(f"目标包名 {package} 不属于基础包 {base_package}")
        issues.extend(f"第 {row_number} 行：{issue}" for issue in row_issues)
        if not row_issues and len(raw) == len(PLACEMENT_HEADERS):
            parsed.append(
                {
                    "artifactRole": role,
                    "layer": layer,
                    "module": module,
                    "package": package,
                }
            )
    for role in sorted(expected_roles - set(seen), key=_role_order):
        layer = ROLE_LAYERS[role]
        if role in LAYER_CHECK_ROLE_LAYERS:
            issues.append(f"缺少 {layer} 层的生成位置核对行（{role}）")
        else:
            issues.append(f"缺少 {layer} 层的 {role} 生成位置")
    if issues:
        raise PlacementValidationError(issues)
    order = {role: index for index, role in enumerate(ROLE_LAYERS)}
    return sorted(parsed, key=lambda item: order[item["artifactRole"]])


def _role_order(role: str) -> int:
    return list(ROLE_LAYERS).index(role)


def _apply_layer_placement_checks(
    template: dict[str, Any], placements: list[dict[str, str]]
) -> None:
    by_role = {item["artifactRole"]: item for item in placements}
    module_keys = {item["path"]: item["key"] for item in template["modules"]}
    layers = {item["layer"]: item for item in template["layers"]}
    for check_id, layer in LAYER_CHECK_SPECS:
        placement = by_role[check_id]
        layer_contract = layers[layer]
        module_key = module_keys[placement["module"]]
        layer_contract["moduleKeys"] = [
            module_key,
            *[item for item in layer_contract["moduleKeys"] if item != module_key],
        ]
        layer_contract["preferredGenerationPackage"] = placement["package"]


def _confirm_contract_tree(value: Any) -> None:
    if isinstance(value, dict):
        confirmation = value.get("humanConfirmation")
        if isinstance(confirmation, dict):
            confirmation["status"] = "CONFIRMED"
            confirmation["summary"] = "用户已在网页核对该模板决策。"
        if value.get("confidenceStatus") in {"NEEDS_CONFIRMATION", "UNSUPPORTED"}:
            value["confidenceStatus"] = "HUMAN_CONFIRMED"
        for child in value.values():
            _confirm_contract_tree(child)
    elif isinstance(value, list):
        for child in value:
            _confirm_contract_tree(child)


def _assert_staging_target(
    output: Path, run_dir: Path, allowed_staging_root: Path
) -> None:
    if output.parent != run_dir or output.name != "java-project":
        raise IntegrationModeError("工程副本输出路径不符合 staging 目录约定。")
    try:
        relative = run_dir.relative_to(allowed_staging_root)
    except ValueError as error:
        raise IntegrationModeError("工程副本输出路径越出允许的 staging 根目录。") from error
    if len(relative.parts) != 1 or relative.parts[0] in {"", ".", ".."}:
        raise IntegrationModeError("staging 会话目录必须是允许根目录下的单个会话。")
