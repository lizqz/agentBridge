"""Gradio UI for the reusable interface-adaptation core library."""

from __future__ import annotations

import html
import json
import logging
import re
import shutil
import sys
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import gradio as gr

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

LOGGER = logging.getLogger(__name__)

from core import (
    align_code_values,
    evaluate_alignment,
    generate_dto_from_document,
    generate_java_enum,
    load_alignment_artifact,
    load_json_data,
    parse_docx,
)
from core.config import load_project_env
from core.llm import call_chat_completion, get_llm_settings
from core.logging_setup import configure_logging
from ir_agent.workflow import (
    WorkflowServices,
    WorkflowSession,
    start_agent_workflow_session,
    stream_agent_workflow_session,
    workflow_session_state,
)
from ir_pipeline.confirmation import (
    PREDECISION_GROUPS,
    actionable_pending,
    apply_pending_correction,
    export_confirmed_ir,
    finalize_pending_group,
    load_confirmation_artifact,
    parse_group_texts,
    pending_choices,
    pending_rows,
    reconcile_pending_confirmations,
    render_group,
    validate_confirmed_ir,
)
from ir_pipeline.validation import validate_group
from webapp.confirmation_evidence import (
    ConfirmationEvidenceContext,
    build_confirmation_evidence,
    render_confirmation_evidence_group,
    unique_explicit_evidence_value,
)
from webapp.confirmation_forms import (
    CHARACTER_ENCODINGS,
    CIPHERTEXT_ENCODINGS,
    CODE_SCOPES,
    CODE_SET_ROLES,
    CRYPTO_MODES,
    CRYPTO_SCHEMES,
    DEFAULT_HTTP_ENDPOINT_TEMPLATE,
    DEPLOYMENT_REFERENCE_TYPE,
    ENTRY_TYPES,
    FIELD_ITEM_TYPES,
    FIELD_TARGET_TYPES,
    HTTP_CONTENT_TYPES,
    MESSAGE_FORMATS,
    PLATFORM_DEFAULT,
    ROUTING_STRATEGIES,
    SOCKET_FRAMINGS,
    ConfirmationFormError,
    apply_code_table_form,
    apply_communication_form,
    apply_crypto_form,
    apply_field_form,
    apply_transaction_form,
    transaction_codes,
)
from webapp.doc_conversion import convert_doc_to_docx
from webapp.guided_confirmation import (
    GUIDED_CIPHERTEXT_ENCODING_CHOICES,
    GUIDED_CRYPTO_MODE_CHOICES,
    GuidedConfirmationError,
    prepare_group_guidance,
    render_group_guidance_summary,
    validated_group_guidance_values,
)
from webapp.integration_mode import (
    DEFAULT_TASK_MODE,
    EXTEND_TASK_MODE,
    PLACEMENT_HEADERS,
    TASK_MODE_CHOICES,
    IntegrationModeError,
    PlacementValidationError,
    analyze_integration_archive,
    build_extension_workflow_services,
    confirm_integration_placements,
)
from webapp.pdf_entry import pdf_entry_enabled
from webapp.project_distiller_tab import build_project_distiller_tab

ALIGNMENT_HEADERS = ["源码", "源名称", "目标码", "置信度", "AI 判断理由"]
DETAIL_HEADERS = ["类型", "源名称", "AI 目标码", "正确目标码", "AI 判断理由"]
DOCUMENT_TABLE_HEADERS = ["表格序号", "识别类型", "标题", "数据行数", "样例字段数"]
PENDING_HEADERS = ["序号", "IR 路径", "提取任务", "状态", "失败原因", "尝试次数"]
GENERATED_FILE_HEADERS = ["类型", "工程内相对路径"]
VALIDATION_HEADERS = ["验证项", "这项在确认什么", "结果", "问题数", "失败摘要"]
VALIDATION_DIAGNOSTIC_HEADERS = ["验证项", "文件", "行号", "编译器错误"]
TRANSACTION_PREVIEW_HEADERS = ["交易码", "交易名称", "入口类型"]
FIELD_PREVIEW_HEADERS = [
    "所属交易",
    "方向",
    "字段名",
    "文档类型",
    "目标类型",
    "是否必填",
    "字段说明",
]
CODE_PREVIEW_HEADERS = ["维度名", "码表 ID", "角色", "适用交易", "码值", "含义"]
CONSISTENCY_HEADERS = [
    "交易",
    "方向",
    "JSON 路径",
    "问题说明",
    "声明值",
    "实际值",
    "原文位置",
    "严重级别",
    "处理状态",
]
ALL_PREVIEW_ITEMS = "__ALL__"

WORKFLOW_STEPS = (
    ("提取", "解析文档并构建 IR"),
    ("人工确认", "核实线索与待部署项"),
    ("决策", "确定工程结构与适配点"),
    ("生成", "按固定模板生成工程"),
    ("验证", "编译并检查 IR 落地"),
)
INTEGRATION_PROGRESS = gr.Progress()

APP_CSS = """
html,
body {
    background: #f3f2f2;
}
.gradio-container {
    --body-background-fill: #f3f2f2;
    --background-fill-primary: #ffffff;
    --background-fill-secondary: #f8f7f7;
    --block-background-fill: #ffffff;
    --block-border-color: #d8d4d3;
    --block-radius: 6px;
    --block-shadow: 0 2px 8px rgba(44, 42, 41, 0.06);
    --border-color-primary: #d8d4d3;
    --border-color-accent: #e60012;
    --input-background-fill: #ffffff;
    --button-primary-background-fill: #e60012;
    --button-primary-background-fill-hover: #c7000b;
    --button-primary-border-color: #e60012;
    --button-secondary-background-fill: #ffffff;
    --button-secondary-background-fill-hover: #f7f4f4;
    --button-secondary-border-color: #c9c5c4;
    --body-text-color: #2c2a29;
    --body-text-color-subdued: #666464;
    --link-text-color: #c7000b;
    --table-even-background-fill: #f7f6f6;
    --table-odd-background-fill: #ffffff;
    --table-row-focus: #fff0f1;
    max-width: 1500px !important;
    padding: 22px 28px 48px !important;
    color: #2c2a29;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
}
.gradio-container,
.gradio-container * {
    letter-spacing: 0;
}
#app-title {
    margin: 0 0 12px;
    padding: 0 0 14px;
    border-bottom: 1px solid #d5d1d0;
}
#app-title h1 {
    margin: 0;
    color: #2c2a29;
    font-size: 28px;
    line-height: 1.25;
    font-weight: 720;
}
@keyframes enterprise-loader-spin {
    to {
        transform: rotate(360deg);
    }
}
.gradio-container div:has(> svg[viewBox="-1200 -1200 3000 3000"]) {
    position: relative;
    width: 38px;
    height: 38px;
    margin: 14px;
}
.gradio-container div:has(> svg[viewBox="-1200 -1200 3000 3000"]) > svg {
    display: none !important;
}
.gradio-container div:has(> svg[viewBox="-1200 -1200 3000 3000"])::before {
    content: "";
    position: absolute;
    inset: 2px;
    box-sizing: border-box;
    border: 3px solid #d8d4d3;
    border-top-color: #e60012;
    border-right-color: #9b0000;
    border-radius: 50%;
    animation: enterprise-loader-spin 780ms linear infinite;
}
.gradio-container div:has(> svg[viewBox="-1200 -1200 3000 3000"])::after {
    content: "";
    position: absolute;
    inset: 11px;
    border: 2px solid #c7000b;
    border-radius: 50%;
    opacity: 0.55;
}
.gradio-container h2 {
    color: #2c2a29;
    font-size: 20px;
    line-height: 1.35;
}
.gradio-container h3 {
    color: #3e3a39;
    font-size: 17px;
    line-height: 1.4;
}
.gradio-container h4,
.gradio-container h5 {
    color: #3e3a39;
    font-size: 15px;
    line-height: 1.45;
}
.gradio-container .tabs > .tab-nav,
.gradio-container [role="tablist"] {
    gap: 4px;
    margin-bottom: 14px;
    border-bottom: 1px solid #d5d1d0;
    background: transparent;
}
.gradio-container .tabs > .tab-nav button,
.gradio-container button[role="tab"] {
    min-height: 40px;
    padding: 8px 15px;
    border: 0;
    border-bottom: 3px solid transparent;
    border-radius: 0;
    color: #666464;
    background: transparent;
    box-shadow: none;
    font-weight: 620;
}
.gradio-container .tabs > .tab-nav button.selected,
.gradio-container button[role="tab"][aria-selected="true"] {
    border-bottom-color: #e60012;
    color: #9b0000;
    background: #fff0f1;
}
.workspace-band {
    margin: 10px 0 16px !important;
    padding: 16px 0 !important;
    border: 0 !important;
    border-top: 1px solid #d8d4d3 !important;
    border-bottom: 1px solid #d8d4d3 !important;
    border-radius: 0 !important;
    background: rgba(255, 255, 255, 0.58) !important;
    box-shadow: none !important;
}
.confirmation-workbench {
    margin: 12px 0 !important;
    padding: 16px !important;
    border: 1px solid #d8d4d3 !important;
    border-left: 4px solid #e60012 !important;
    border-radius: 6px !important;
    background: #ffffff !important;
    box-shadow: 0 4px 14px rgba(44, 42, 41, 0.08) !important;
}
.gradio-container button {
    min-height: 38px;
    border-radius: 6px !important;
    font-weight: 640 !important;
    transition: border-color 140ms ease, background-color 140ms ease,
        box-shadow 140ms ease, transform 140ms ease;
}
.gradio-container button.primary {
    border-color: #e60012 !important;
    background: #e60012 !important;
    color: #ffffff !important;
    box-shadow: 0 2px 7px rgba(230, 0, 18, 0.2);
}
.gradio-container button.primary:hover {
    border-color: #c7000b !important;
    background: #c7000b !important;
    box-shadow: 0 4px 10px rgba(199, 0, 11, 0.24);
}
.gradio-container button.secondary {
    border-color: #c9c5c4 !important;
    background: #ffffff !important;
    color: #3e3a39 !important;
}
.gradio-container button.secondary:hover {
    border-color: #999493 !important;
    background: #f7f4f4 !important;
}
.primary-cta button,
button.primary-cta {
    min-height: 44px !important;
    border-color: #c7000b !important;
    background: #c7000b !important;
    box-shadow: 0 5px 14px rgba(155, 0, 0, 0.24) !important;
    font-weight: 700 !important;
}
.primary-cta button:hover,
button.primary-cta:hover {
    background: #9b0000 !important;
    box-shadow: 0 7px 17px rgba(155, 0, 0, 0.28) !important;
    transform: translateY(-1px);
}
.gradio-container input:not([type="checkbox"]):not([type="radio"]),
.gradio-container textarea,
.gradio-container select {
    border-color: #cdc9c8 !important;
    border-radius: 6px !important;
    background: #ffffff !important;
}
.gradio-container input:not([type="checkbox"]):not([type="radio"]):focus,
.gradio-container textarea:focus,
.gradio-container select:focus {
    border-color: #e60012 !important;
    box-shadow: 0 0 0 3px rgba(230, 0, 18, 0.13) !important;
}
.gradio-container input[type="checkbox"] {
    width: 20px !important;
    height: 20px !important;
    flex: 0 0 20px;
    border: 2px solid #666464 !important;
    background-color: #ffffff !important;
}
.gradio-container input[type="checkbox"]:checked,
.gradio-container input[type="checkbox"]:checked:hover,
.gradio-container input[type="checkbox"]:checked:focus {
    border-color: #9b0000 !important;
    background-color: #e60012 !important;
    background-image: var(--checkbox-check) !important;
    box-shadow: 0 0 0 3px rgba(230, 0, 18, 0.2) !important;
}
.gradio-container [data-testid="checkbox-group"] label.selected {
    border-color: #e60012 !important;
    background: #ffe6e8 !important;
    color: #9b0000 !important;
    box-shadow: inset 0 0 0 1px #e60012;
    font-weight: 700 !important;
}
.gradio-container input[type="radio"] {
    border-color: #666464 !important;
    background-color: #ffffff !important;
}
.gradio-container input[type="radio"]:checked,
.gradio-container input[type="radio"]:checked:hover,
.gradio-container input[type="radio"]:checked:focus {
    border-color: #e60012 !important;
    background-color: #e60012 !important;
    box-shadow: inset 0 0 0 4px #ffffff, 0 0 0 3px rgba(230, 0, 18, 0.16) !important;
}
.gradio-container label.selected:has(input[type="radio"]) {
    border-color: #e60012 !important;
    background: #fff0f1 !important;
    color: #9b0000 !important;
}
.gradio-container .table-wrap {
    overflow: auto;
    border: 1px solid #d5d1d0 !important;
    border-radius: 6px !important;
    background: #ffffff;
    box-shadow: 0 2px 8px rgba(44, 42, 41, 0.06);
}
.gradio-container .table-wrap[role="grid"],
.gradio-container .table-wrap[role="grid"] table {
    overscroll-behavior-x: contain;
    overscroll-behavior-y: auto;
}
.gradio-container table {
    border-collapse: separate;
    border-spacing: 0;
    color: #2c2a29;
    font-size: 13px;
}
.gradio-container table thead th {
    border-bottom: 1px solid #bdb8b7 !important;
    background: #ece9e8 !important;
    color: #2c2a29 !important;
    font-weight: 700 !important;
}
.gradio-container table th,
.gradio-container table td {
    padding: 9px 11px !important;
    border-color: #e2dfde !important;
    line-height: 1.45;
}
.gradio-container details {
    border-color: #d8d4d3 !important;
    border-radius: 6px !important;
    background: #ffffff;
}
.gradio-container details > summary {
    padding: 10px 12px;
    color: #3e3a39;
    font-weight: 650;
}
.gradio-container details[open] > summary {
    border-bottom: 1px solid #e2dfde;
    background: #f7f5f5;
}
.gradio-container .fixed-scroll-accordion {
    overflow: hidden !important;
}
.gradio-container .fixed-scroll-accordion > button.label-wrap {
    min-height: 44px;
    flex: 0 0 44px;
    background: #f7f5f5;
}
.gradio-container .fixed-scroll-accordion > button.label-wrap + div {
    height: min(320px, 52vh) !important;
    min-height: min(320px, 52vh) !important;
    max-height: min(320px, 52vh) !important;
    overflow-x: hidden !important;
    overflow-y: auto !important;
    overscroll-behavior-x: contain;
    overscroll-behavior-y: auto;
    scrollbar-gutter: stable;
}
.gradio-container .single-table-scroll-accordion > button.label-wrap + div {
    overflow-y: hidden !important;
}
.gradio-container .single-table-scroll-accordion .table-wrap[role="grid"] {
    box-sizing: border-box;
    height: 260px !important;
    min-height: 260px !important;
    max-height: 260px !important;
}
.gradio-container .extraction-details-scroll-accordion > button.label-wrap + div {
    height: min(680px, 76vh) !important;
    min-height: min(680px, 76vh) !important;
    max-height: min(680px, 76vh) !important;
    overflow-x: hidden !important;
    overflow-y: auto !important;
}
.gradio-container .fixed-preview-table .table-wrap[role="grid"] {
    box-sizing: border-box;
    resize: none !important;
}
.gradio-container .preview-table-compact .table-wrap[role="grid"] {
    height: 220px !important;
    min-height: 220px !important;
    max-height: 220px !important;
}
.gradio-container .preview-table-standard .table-wrap[role="grid"] {
    height: 420px !important;
    min-height: 420px !important;
    max-height: 420px !important;
}
.gradio-container .fixed-scroll-accordion
    .table-wrap[role="grid"]
    svelte-virtual-table-viewport > table.table {
    overflow-anchor: none;
    overscroll-behavior-x: contain;
    overscroll-behavior-y: auto;
    scrollbar-gutter: stable;
}
.gradio-container .table-wrap[role="grid"]
    svelte-virtual-table-viewport > table.table > thead {
    position: sticky !important;
    top: 0 !important;
    z-index: 5;
    background: #ece9e8 !important;
    background-clip: padding-box;
    transform: none !important;
}
.gradio-container .table-wrap[role="grid"]
    svelte-virtual-table-viewport > table.table > thead > tr > th {
    position: sticky !important;
    top: 0 !important;
    z-index: 6;
    background: #ece9e8 !important;
    background-clip: padding-box;
    box-shadow: inset 0 -1px #bdb8b7;
}
.gradio-container .generated-files-scroll-accordion > button.label-wrap + div {
    height: min(580px, 72vh) !important;
    min-height: min(580px, 72vh) !important;
    max-height: min(580px, 72vh) !important;
}
.gradio-container .generated-files-scroll-accordion .table-wrap[role="grid"] {
    height: min(520px, 64vh) !important;
    min-height: min(520px, 64vh) !important;
    max-height: min(520px, 64vh) !important;
}
#validation-gates-table td:nth-child(2) {
    color: #666464 !important;
    font-size: 12px !important;
    line-height: 1.5 !important;
}
#protocol-consistency-summary,
#communication-routing-guidance {
    margin-bottom: 10px;
    padding: 10px 12px;
    border-left: 3px solid #e60012;
    background: #fff4f4;
    color: #3e3a39;
}
#protocol-consistency-summary p,
#communication-routing-guidance p {
    margin: 0;
}
.compact-upload > .wrap,
.compact-upload > button {
    height: 156px !important;
    min-height: 156px !important;
}
.gradio-container .prose {
    color: #3e3a39;
    line-height: 1.65;
}
#workflow-progress {
    position: sticky;
    top: 0;
    z-index: 20;
    background: rgba(243, 242, 242, 0.96);
    padding: 8px 0 10px;
    backdrop-filter: blur(8px);
}
#workflow-progress .workflow-strip {
    display: grid;
    grid-template-columns: repeat(5, minmax(148px, 1fr));
    overflow-x: auto;
    border: 1px solid #d5d1d0;
    border-radius: 6px;
    background: #ffffff;
    box-shadow: 0 3px 10px rgba(44, 42, 41, 0.08);
}
#workflow-progress .workflow-step {
    display: grid;
    grid-template-columns: 30px minmax(0, 1fr);
    gap: 8px;
    align-items: center;
    min-height: 64px;
    padding: 8px 10px;
    border-left: 3px solid transparent;
}
#workflow-progress .workflow-step + .workflow-step {
    border-top: 0;
    box-shadow: inset 1px 0 #e2dfde;
}
#workflow-progress .workflow-index {
    display: grid;
    place-items: center;
    width: 28px;
    height: 28px;
    border: 1px solid #aaa5a4;
    border-radius: 50%;
    color: #666464;
    font-weight: 700;
}
#workflow-progress strong,
#workflow-progress small {
    display: block;
    letter-spacing: 0;
}
#workflow-progress strong {
    color: #2c2a29;
    font-size: 14px;
}
#workflow-progress small {
    margin-top: 2px;
    color: #666464;
    font-size: 12px;
    line-height: 1.35;
}
#workflow-progress .is-complete .workflow-index {
    border-color: #666464;
    background: #f1f0f0;
    color: #3e3a39;
}
#workflow-progress .is-active {
    border-left-color: #e60012;
    background: #fff0f1;
}
#workflow-progress .is-active .workflow-index {
    border-color: #e60012;
    background: #e60012;
    color: #ffffff;
}
#workflow-progress .is-error {
    border-left-color: #9b0000;
    background: #fff0f1;
}
#workflow-progress .is-error .workflow-index {
    border-color: #9b0000;
    background: #9b0000;
    color: #ffffff;
}
@media (max-width: 800px) {
    .gradio-container {
        padding: 12px 12px 32px !important;
    }
    #app-title h1 {
        font-size: 24px;
    }
    .confirmation-workbench {
        padding: 12px !important;
    }
    #workflow-progress .workflow-strip {
        grid-template-columns: repeat(5, minmax(160px, 1fr));
    }
}
#project-distiller-results .table-wrap[role="grid"] {
    overflow-x: auto !important;
    overscroll-behavior-x: contain;
}
#project-distiller-results .table-wrap[role="grid"] > table.fixed-layout {
    min-width: 1400px !important;
}
#project-distiller-ai-reading {
    margin: 14px 0 10px;
    padding: 14px 18px;
    border: 1px solid #e4c8ca;
    border-left: 4px solid #c7000b;
    border-radius: 6px;
    background: #fff5f5;
}
#project-distiller-ai-reading:has(span.md:empty) {
    display: none;
}
.toast-wrap {
    top: 16px !important;
    right: 16px !important;
    z-index: 10000 !important;
}
.toast-body.error {
    border: 2px solid #c7000b !important;
    background: #fff1f0 !important;
    box-shadow: 0 12px 30px rgba(155, 0, 0, 0.22) !important;
}
.toast-body.error .toast-title,
.toast-body.error .toast-text,
.toast-body.error .toast-icon {
    color: #9b0000 !important;
}
.toast-body.error .toast-text {
    font-size: 15px !important;
    font-weight: 650 !important;
    line-height: 1.5 !important;
}
.workflow-scroll-target {
    scroll-margin-top: 96px;
}
"""


def _scroll_to_first_visible_js(*element_ids: str) -> str:
    """Build a browser-only callback that moves to the next visible workflow area."""

    ids_json = json.dumps(list(element_ids), ensure_ascii=True)
    return (
        "() => {\n"
        f"        const ids = {ids_json};\n"
        """        const move = () => {
            const target = ids
                .map((id) => document.getElementById(id))
                .find((element) => {
                    if (!element) return false;
                    const style = window.getComputedStyle(element);
                    const rect = element.getBoundingClientRect();
                    return style.display !== "none"
                        && style.visibility !== "hidden"
                        && rect.width > 0
                        && rect.height > 0;
                });
            if (!target) return;
            const sticky = document.getElementById("workflow-progress");
            const stickyHeight = sticky && sticky.getBoundingClientRect().height > 0
                ? sticky.getBoundingClientRect().height
                : 0;
            const top = Math.max(
                0,
                window.scrollY + target.getBoundingClientRect().top - stickyHeight - 16,
            );
            const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches
                ? "auto"
                : "smooth";
            window.scrollTo({top, behavior});
        };
        window.requestAnimationFrame(() => window.requestAnimationFrame(move));
    }"""
    )


def _scroll_after(event: Any, *element_ids: str) -> Any:
    return event.then(
        None,
        js=_scroll_to_first_visible_js(*element_ids),
        queue=False,
        show_progress="hidden",
        scroll_to_output=False,
    )


def _persistent_confirmation_error(error: Exception) -> gr.Error:
    """Keep actionable confirmation failures visible until the user closes them."""

    return gr.Error(str(error), duration=None)

TEMPLATE_OVERVIEW = """
生成器使用 `ir_engine/templates/` 中的固定模板，再将已确认 IR 的交易、字段、通讯和决策结果填入骨架。

| 模块 | 固定骨架 | 主要模板 |
| --- | --- | --- |
| `api` | 请求/应答 DTO、公共基类、`InteractApi` / `OperateApi` / `PushDataApi` 契约 | `dto.java.tpl`、`api.java.tpl`、`empty-class.java.tpl` |
| `db` | 固定 Maven 模块与持久化决策落点；IR 未声明持久化时不自行生成表和 SQL | `module-pom.xml.tpl`、`constants.java.tpl` |
| `impl` | HTTP/Socket 入口、编排类、Manager/Context 业务留桩、加密与地区配置元数据 | `entry.java.tpl`、`interact.java.tpl`、`manager.java.tpl`、`context.java.tpl`、`constants.java.tpl` |

生成节点只能填充上述确定性骨架；未在 IR 中确认的业务规则保留为明确的 `TODO` 留桩。
"""

REFERENCE_TYPE_CHOICES = (
    ("配置中心配置项", "CONFIG_ITEM"),
    ("环境变量", "ENVIRONMENT_VARIABLE"),
    ("密钥管理服务别名", "SECRET_ALIAS"),
    ("暂不确定 / 待部署配置", DEPLOYMENT_REFERENCE_TYPE),
)
CRYPTO_MODE_CHOICES = (
    "ECB",
    "CBC",
    "GCM",
    ("暂不确定 / 沿用平台默认", PLATFORM_DEFAULT),
)
CIPHERTEXT_ENCODING_CHOICES = (
    "BASE64",
    "HEX",
    ("暂不确定 / 沿用平台默认", PLATFORM_DEFAULT),
)
SESSION_KEY_LENGTH_CHOICES = (
    ("16 字节", 16),
    ("24 字节", 24),
    ("32 字节", 32),
    ("暂不确定 / 沿用平台默认", PLATFORM_DEFAULT),
)

load_project_env()

_SESSION_LOCK = threading.Lock()
_WORKFLOW_SESSIONS: dict[str, WorkflowSession] = {}


def _selected_input(file_path: str | None, pasted: str, label: str) -> Any:
    if file_path:
        return file_path
    if pasted and pasted.strip():
        return pasted
    raise gr.Error(f"请上传或粘贴{label}")


def _alignment_rows(artifact: dict) -> list:
    return [
        [
            item.get("src_code", ""),
            item.get("src_name", ""),
            item.get("matched_code"),
            item.get("confidence"),
            item.get("reason", ""),
        ]
        for item in artifact.get("results", [])
    ]


def _detail_rows(score: dict | None) -> list:
    if not score:
        return []
    return [
        [
            item.get("type", ""),
            item.get("src_name", ""),
            item.get("ai_code"),
            item.get("expected_code", ""),
            item.get("ai_reason", ""),
        ]
        for item in score.get("details", [])
    ]


def _score_markdown(score: dict | None, artifact: dict) -> str:
    if artifact.get("parse_error"):
        return f"**模型结果解析失败：** {artifact['parse_error']}"
    if score is None:
        return "未提供标准答案，本次未计算准确率。"
    return (
        f"**准确率：{score['accuracy']:.2%}**　"
        f"总数 {score['total']}　正确 {score['correct']}　"
        f"配错 {score['wrong']}　漏配 {score['missing']}　"
        f"未纳入评分 {len(score['unscored'])}"
    )


def _run_mapping(
    source_file: str | None,
    source_text: str,
    target_file: str | None,
    target_text: str,
    answer_file: str | None,
    answer_text: str,
) -> tuple[list, str, list, str, str]:
    try:
        source = _selected_input(source_file, source_text, "源侧码值表")
        target = _selected_input(target_file, target_text, "目标侧码值表")
        output_path = PROJECT_ROOT / "ai_result.json"
        artifact = align_code_values(source, target, output_path=output_path)

        score = None
        if answer_file or (answer_text and answer_text.strip()):
            answer = answer_file or answer_text
            score = evaluate_alignment(artifact, answer)
        rendered = json.dumps(artifact, ensure_ascii=False, indent=2)
        return (
            _alignment_rows(artifact),
            _score_markdown(score, artifact),
            _detail_rows(score),
            rendered,
            str(output_path),
        )
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _sample_texts(target_system: str) -> tuple[str, str, str]:
    if target_system == "授信":
        target_name = "sx_zjlx.json"
        answer_name = "answer_sxzjlx.json"
    else:
        target_name = "cif_zjlx.json"
        answer_name = "answer_cifzjlx.json"
    values = [
        load_json_data(PROJECT_ROOT / "request_zjlx.json"),
        load_json_data(PROJECT_ROOT / target_name),
        load_json_data(PROJECT_ROOT / answer_name),
    ]
    return tuple(json.dumps(value, ensure_ascii=False, indent=2) for value in values)


def _run_experiment(
    result_file: str | None,
    result_text: str,
    answer_file: str | None,
    answer_text: str,
    target_system: str,
) -> tuple[list, str, list, str]:
    try:
        if result_file or (result_text and result_text.strip()):
            result_input = result_file or result_text
        else:
            result_input = PROJECT_ROOT / "ai_result.json"
            if not result_input.is_file():
                raise gr.Error("项目根目录尚无 ai_result.json，请先运行一次映射")

        if answer_file or (answer_text and answer_text.strip()):
            answer_input = answer_file or answer_text
        else:
            answer_name = (
                "answer_sxzjlx.json"
                if target_system == "授信"
                else "answer_cifzjlx.json"
            )
            answer_input = PROJECT_ROOT / answer_name

        artifact = load_alignment_artifact(result_input)
        score = evaluate_alignment(artifact, answer_input)
        rendered = json.dumps(artifact, ensure_ascii=False, indent=2)
        return (
            _alignment_rows(artifact),
            _score_markdown(score, artifact),
            _detail_rows(score),
            rendered,
        )
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _generate_java_enum(
    result_text: str,
    class_name: str,
    constant_prefix: str,
    confidence_threshold: float,
) -> tuple[str, str]:
    try:
        if not result_text or not result_text.strip():
            raise gr.Error("请先完成码值映射对齐")
        generated = generate_java_enum(
            result_text,
            class_name=class_name,
            constant_prefix=constant_prefix,
            confidence_threshold=confidence_threshold,
        )
        summary = (
            f"**已生成 {generated.class_name}**　"
            f"纳入 {generated.included_count} 条　"
            f"待人工确认 {generated.pending_count} 条　"
            f"阈值 {generated.confidence_threshold:.2f}"
        )
        return summary, generated.code
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _parse_docx_upload(document_file: str | None) -> tuple[list, dict, str]:
    try:
        if not document_file:
            raise gr.Error("请先上传 DOCX 接口文档")
        parsed = parse_docx(str(convert_doc_to_docx(Path(document_file))))
        rows = [
            [
                table.index,
                table.kind_label,
                table.title,
                table.row_count,
                len(table.sample_field_names),
            ]
            for table in parsed.tables
        ]
        choices = [
            (
                f"表 {table.index} | {table.title} | {table.row_count} 个字段",
                str(table.index),
            )
            for table in parsed.field_tables
        ]
        selected = choices[0][1] if choices else None
        summary = (
            f"**识别完成：{parsed.source_name}**　"
            f"总表格 {parsed.table_count} 张　"
            f"字段定义表 {len(parsed.field_tables)} 张　"
            f"码值表 {len(parsed.code_tables)} 张　"
            f"已跳过 {len(parsed.skipped_table_indices)} 张"
        )
        return rows, gr.update(choices=choices, value=selected), summary
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _generate_java_dto(
    document_file: str | None, table_index: str | None, class_name: str
) -> tuple[str, str, str, str, str]:
    try:
        if not document_file:
            raise gr.Error("请先上传 DOCX 接口文档")
        if table_index in (None, ""):
            raise gr.Error("请先解析文档并选择一张字段定义表")
        result = generate_dto_from_document(
            str(convert_doc_to_docx(Path(document_file))),
            table_index=int(table_index),
            class_name=class_name,
        )
        if result.extraction.parse_error:
            model_output = (
                result.extraction.cleaned_response
                or result.extraction.raw_response
                or "[]"
            )
            return (
                f"**模型结果解析失败：** {result.extraction.parse_error}",
                model_output,
                "",
                "未执行反序列化结构校验。",
                json.dumps([], ensure_ascii=False, indent=2),
            )

        fields_json = json.dumps(
            [field.as_dict() for field in result.extraction.fields],
            ensure_ascii=False,
            indent=2,
        )
        validation = result.validation
        if validation is None:
            validation_summary = "未执行反序列化结构校验。"
            unmatched = []
        elif validation.total == 0:
            validation_summary = "文档中未识别到可用 JSON 样例，无法计算通过率。"
            unmatched = validation.unmatched_sample_fields
        else:
            status = "通过" if validation.passed else "未通过"
            validation_summary = (
                f"**反序列化结构校验：{status}**　"
                f"通过率 {validation.pass_rate:.2%}　"
                f"匹配 {validation.matched}/{validation.total}"
            )
            unmatched = validation.unmatched_sample_fields

        warning_text = ""
        if result.extraction.warnings:
            warning_text = "　警告：" + "；".join(result.extraction.warnings)
        generation_summary = (
            f"**已生成 {result.dto.class_name}**　"
            f"抽取 {len(result.extraction.fields)} 个字段{warning_text}"
        )
        return (
            generation_summary,
            fields_json,
            result.dto.code,
            validation_summary,
            json.dumps(unmatched, ensure_ascii=False, indent=2),
        )
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _group_outputs(partial_ir: dict[str, Any]) -> tuple[str, ...]:
    return tuple(render_group(partial_ir[name]) for name in PREDECISION_GROUPS)


def _preview_text(value: Any, fallback: str = "") -> str:
    return fallback if value is None or value == "" else str(value)


def _transaction_preview_rows(partial_ir: dict[str, Any]) -> list[list[str]]:
    return [
        [
            _preview_text(item.get("transactionCode")),
            _preview_text(item.get("transactionName")),
            _preview_text(item.get("entryType"), "待确认"),
        ]
        for item in partial_ir.get("transactions", []) or []
        if isinstance(item, dict)
    ]


def _field_preview_rows(
    partial_ir: dict[str, Any], transaction_filter: str = ALL_PREVIEW_ITEMS
) -> list[list[str]]:
    rows: list[list[str]] = []
    for table in partial_ir.get("fieldTables", []) or []:
        if not isinstance(table, dict):
            continue
        transaction_code = _preview_text(table.get("transactionCode"))
        if transaction_filter not in ("", ALL_PREVIEW_ITEMS, transaction_code):
            continue
        for field_key, direction in (("requestFields", "请求"), ("responseFields", "应答")):
            for field in table.get(field_key, []) or []:
                if not isinstance(field, dict):
                    continue
                field_type = field.get("type", {})
                if not isinstance(field_type, dict):
                    field_type = {}
                rows.append(
                    [
                        transaction_code,
                        direction,
                        _preview_text(field.get("name")),
                        _preview_text(field_type.get("documentType")),
                        _preview_text(field_type.get("targetType"), "待确认"),
                        "是" if field.get("required") else "否",
                        _preview_text(field.get("description")),
                    ]
                )
    return rows


def _code_preview_rows(
    partial_ir: dict[str, Any], dimension_filter: str = ALL_PREVIEW_ITEMS
) -> list[list[str]]:
    rows: list[list[str]] = []
    for table in partial_ir.get("codeTables", []) or []:
        if not isinstance(table, dict):
            continue
        dimension = _preview_text(table.get("dimensionName"))
        if dimension_filter not in ("", ALL_PREVIEW_ITEMS, dimension):
            continue
        transactions = ", ".join(
            _preview_text(item)
            for item in table.get("transactionCodes", []) or []
            if item
        )
        for value in table.get("values", []) or []:
            if not isinstance(value, dict):
                continue
            rows.append(
                [
                    dimension,
                    _preview_text(table.get("codeSetId")),
                    _preview_text(table.get("codeSetRole")),
                    transactions or "全局",
                    _preview_text(value.get("code")),
                    _preview_text(value.get("meaning")),
                ]
            )
    return rows


def _consistency_finding_rows(findings: list[dict[str, Any]]) -> list[list[str]]:
    def cell(value: Any) -> str:
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return "\n".join(value)
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        return _preview_text(value)

    direction_labels = {
        "request": "请求",
        "response": "响应",
        "general": "通用",
        "multiple": "多处",
    }
    severity_labels = {"ERROR": "错误", "WARNING": "警告", "INFO": "提示"}
    return [
        [
            cell(item.get("transactionCode")),
            direction_labels.get(
                str(item.get("direction", "")), cell(item.get("direction"))
            ),
            cell(item.get("jsonPath")),
            cell(item.get("message")),
            cell(item.get("declaredValue")),
            cell(item.get("actualValue")),
            cell(item.get("sourceLocation")),
            severity_labels.get(
                str(item.get("severity", "")), cell(item.get("severity"))
            ),
            cell(item.get("status")),
        ]
        for item in findings or []
        if isinstance(item, dict)
    ]


def _consistency_review_summary(rows: Any) -> str:
    """Explain the consistency audit and calibrate what its result means."""

    if hasattr(rows, "values") and hasattr(rows.values, "tolist"):
        rows = rows.values.tolist()
    normalized_rows = [
        list(row)
        for row in (rows or [])
        if isinstance(row, (list, tuple)) and len(row) >= 8
    ]
    purpose = (
        "文档中的字段定义、码值范围和请求/响应方向可能互相矛盾；"
        "这项核查用于自动找出人工逐条比对时容易遗漏的内部冲突。"
    )
    if not normalized_rows:
        result = (
            "**本次核查未发现已支持类型的内部矛盾。** "
            "这表示字段、码值和方向声明之间没有命中当前核查规则，"
            "不代表文档质量完全没有问题，也不覆盖尚未建模的业务语义。"
        )
        return f"{purpose}\n\n{result}"

    severity_counts = {"错误": 0, "警告": 0, "提示": 0}
    for row in normalized_rows:
        severity = str(row[7] or "").strip()
        if severity in severity_counts:
            severity_counts[severity] += 1
    count_text = "、".join(
        f"{name} {count} 处"
        for name, count in severity_counts.items()
        if count
    )
    count_text = count_text or "严重级别待核对"
    if severity_counts["错误"]:
        impact = (
            "其中错误级问题会降低相关生成结果的可信度；应先核对原文和确认值，"
            "未处理前不应把对应产物视为可直接联调。"
        )
    elif severity_counts["警告"]:
        impact = (
            "目前没有命中错误级冲突，但警告表示局部声明仍需人工核对；"
            "相关生成结果可以继续预览，不宜跳过复核直接联调。"
        )
    else:
        impact = (
            "目前仅有提示项，没有命中错误或警告级冲突；"
            "仍需核对当前规则没有覆盖的业务语义。"
        )
    result = (
        f"**本次发现 {len(normalized_rows)} 处矛盾或风险（{count_text}）。** "
        f"{impact}"
    )
    return f"{purpose}\n\n{result}"


def _extraction_preview_updates(
    partial_ir: dict[str, Any],
    transaction_filter: str = ALL_PREVIEW_ITEMS,
    dimension_filter: str = ALL_PREVIEW_ITEMS,
) -> tuple[list[list[str]], Any, list[list[str]], Any, list[list[str]]]:
    transaction_codes = [
        _preview_text(item.get("transactionCode"))
        for item in partial_ir.get("transactions", []) or []
        if isinstance(item, dict) and item.get("transactionCode")
    ]
    transaction_codes.extend(
        _preview_text(item.get("transactionCode"))
        for item in partial_ir.get("fieldTables", []) or []
        if isinstance(item, dict)
        and item.get("transactionCode")
        and item.get("transactionCode") not in transaction_codes
    )
    dimensions = list(
        dict.fromkeys(
            _preview_text(item.get("dimensionName"))
            for item in partial_ir.get("codeTables", []) or []
            if isinstance(item, dict) and item.get("dimensionName")
        )
    )
    selected_transaction = (
        transaction_filter
        if transaction_filter in transaction_codes
        else ALL_PREVIEW_ITEMS
    )
    selected_dimension = (
        dimension_filter if dimension_filter in dimensions else ALL_PREVIEW_ITEMS
    )
    return (
        _transaction_preview_rows(partial_ir),
        gr.update(
            choices=[("全部交易", ALL_PREVIEW_ITEMS), *transaction_codes],
            value=selected_transaction,
        ),
        _field_preview_rows(partial_ir, selected_transaction),
        gr.update(
            choices=[("全部维度", ALL_PREVIEW_ITEMS), *dimensions],
            value=selected_dimension,
        ),
        _code_preview_rows(partial_ir, selected_dimension),
    )


def _confirmation_summary(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> str:
    field_count = sum(
        len(table.get("requestFields", [])) + len(table.get("responseFields", []))
        for table in partial_ir.get("fieldTables", [])
        if isinstance(table, dict)
    )
    code_count = sum(
        len(table.get("values", []))
        for table in partial_ir.get("codeTables", [])
        if isinstance(table, dict)
    )
    manual_count = len(actionable_pending(pending))
    return (
        f"**已加载节点①产物**　"
        f"交易 {len(partial_ir.get('transactions', []))} 笔　"
        f"字段 {field_count} 个　码值 {code_count} 个　"
        f"待人工确认 {manual_count} 项"
    )


def _extraction_status(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> str:
    manual_count = len(actionable_pending(pending))
    if not pending:
        return "**节点①提取成功，可进入节点②确认。** 待确认 0 项"

    if not _unusable_core_structure(partial_ir):
        return (
            "**节点①部分提取成功，进入节点②人工确认。** "
            f"仍有 {manual_count} 项需要核对或补全。"
        )

    reasons = " ".join(str(item.get("reason", "")) for item in pending)
    if any(
        marker in reasons
        for marker in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "LLM 请求失败")
    ):
        return (
            "**节点①未获得可用的接口核心结构。** 模型请求未成功，"
            "请检查页面下方失败原因和项目根目录 `.env` 配置后重新上传。"
        )

    return (
        "**节点①未获得可用的接口核心结构。** 交易清单、字段表和通讯入口均为空。"
        "当前文档可能缺少完整接口定义；请上传包含交易码、请求/响应字段表以及 "
        "HTTP 或 Socket 通讯定义的接口规范文档，并查看下方失败原因。"
        "不要为继续流程而编造缺少文档证据的 JSON。"
    )


def _unusable_core_structure(partial_ir: dict[str, Any]) -> bool:
    return all(
        not isinstance(partial_ir.get(group_name), list) or not partial_ir[group_name]
        for group_name in ("transactions", "fieldTables", "communications")
    )


def _tracked_extraction_services(progress: gr.Progress) -> WorkflowServices:
    attempts: dict[str, int] = {}
    labels = {
        "transactions": "交易清单",
        "fieldTables": "字段表",
        "codeTables": "码值表",
        "cryptography": "加解密规则",
        "communications": "通讯入口",
        "naturalLanguageContradictions": "自然语言矛盾",
    }

    def tracked_llm(messages: list[dict[str, str]]) -> Any:
        system = messages[0].get("content", "") if messages else ""
        marker = "[IR_NARROW_TASK:"
        start = system.find(marker)
        end = system.find("]", start + len(marker)) if start >= 0 else -1
        task_id = (
            system[start + len(marker) : end] if start >= 0 and end >= 0 else "unknown"
        )
        attempts[task_id] = attempts.get(task_id, 0) + 1
        request_count = sum(attempts.values())
        group_name = task_id.split(":", 1)[0]
        label = labels.get(group_name, "接口信息")
        progress(
            (request_count, None),
            desc=f"节点①：正在提取{label}（第 {attempts[task_id]} 次尝试）",
            unit="次",
        )
        response = call_chat_completion(messages)
        progress(
            (request_count, None),
            desc=f"节点①：{label}已返回，正在校验证据与结构",
            unit="次",
        )
        return response

    return WorkflowServices(llm_callable=tracked_llm)


def _task_mode_updates(
    mode: str,
    workflow_session_id: str = "",
) -> tuple[Any, ...]:
    extending = mode == EXTEND_TASK_MODE
    reset = list(_reset_integration_archive_state(None, workflow_session_id))
    reset[8] = gr.update(interactive=not extending, value=None)
    reset[15] = (
        "**请先上传并分析已有 Java 工程。** 骨架和生成位置确认后，接口文档上传才会解锁。"
        if extending
        else "**等待上传接口文档。**"
    )
    return (
        gr.update(visible=extending),
        gr.update(value=None),
        *reset,
    )


def _reset_integration_archive_state(
    archive_path: str | None,
    workflow_session_id: str = "",
) -> tuple[Any, ...]:
    if workflow_session_id:
        _discard_workflow_session(workflow_session_id)
    archive_selected = bool(str(archive_path or "").strip())
    integration_status = (
        "**已选择新的 Java 工程。** 请点击“理解工程骨架”并重新确认生成位置。"
        if archive_selected
        else "**等待上传 Java 工程 ZIP。**"
    )
    return (
        "",
        integration_status,
        "",
        gr.update(value=[], interactive=False),
        None,
        "",
        None,
        gr.update(interactive=False),
        gr.update(value=None, interactive=False),
        "",
        [],
        {},
        gr.update(visible=False),
        gr.update(visible=False),
        gr.update(interactive=False),
        "**请先分析并确认当前 Java 工程。** 新骨架确认后，接口文档上传才会解锁。",
        _workflow_progress_bar(),
        gr.update(visible=False),
    )


def _run_integration_distillation(
    archive_path: str | None,
    progress: gr.Progress = INTEGRATION_PROGRESS,
) -> tuple[Any, ...]:
    if not archive_path:
        return (
            "",
            "**骨架分析失败：请先上传 Java 项目 ZIP。**",
            "",
            gr.update(value=[], interactive=False),
            None,
            gr.update(interactive=False),
            None,
            "",
        )
    try:
        progress(0.01, desc="正在准备骨架分析")
        result = analyze_integration_archive(
            archive_path,
            output_root=PROJECT_ROOT / "generated" / "integrated-runs",
            progress_callback=lambda value, description: progress(
                value,
                desc=description,
            ),
        )
        progress(1, desc="骨架理解完成，请核对七层骨架与生成位置")
        context_id, status, interpretation, rows, template_path = result
        return (
            context_id,
            status,
            interpretation,
            gr.update(value=rows, interactive=True),
            template_path,
            gr.update(interactive=True),
            None,
            "七层位置建议已填充。如需删除行，先点击该行任意单元格再点击“删除选中行”。",
        )
    except Exception as error:  # noqa: BLE001 - surface actionable environment errors
        return (
            "",
            f"**骨架分析失败：** {error}",
            "",
            gr.update(value=[], interactive=False),
            None,
            gr.update(interactive=False),
            None,
            "",
        )


def _select_integration_placement(evt: gr.SelectData) -> tuple[int | None, str]:
    index = evt.index
    row_index = index[0] if isinstance(index, (list, tuple)) else index
    if not isinstance(row_index, int) or row_index < 0:
        return None, "请点击要删除行中的任意单元格。"
    return row_index, f"已选中第 {row_index + 1} 行，可点击“删除选中行”。"


def _delete_integration_placement(
    rows: list[list[Any]], selected_row: int | None
) -> tuple[Any, None, str]:
    normalized = [list(row) for row in (rows or [])]
    if not isinstance(selected_row, int) or not 0 <= selected_row < len(normalized):
        return gr.update(), None, "请先点击要删除行中的任意单元格。"
    removed = normalized.pop(selected_row)
    role = str(removed[0]).strip() if removed else "未命名角色"
    return (
        gr.update(value=normalized),
        None,
        (
            f"已删除第 {selected_row + 1} 行（{role or '未命名角色'}）。"
            "确认时会明确列出因此缺少的层或产物角色。"
        ),
    )


def _confirm_integration_for_web(
    context_id: str,
    rows: list[list[Any]],
) -> tuple[Any, ...]:
    try:
        status, confirmed_id = confirm_integration_placements(context_id, rows)
        return (
            status,
            confirmed_id,
            gr.update(interactive=True),
            "**骨架模板和生成位置已确认。** 请上传本次要新增的接口文档。",
            gr.update(visible=True),
        )
    except (IntegrationModeError, OSError, ValueError) as error:
        if isinstance(error, PlacementValidationError):
            details = "\n".join(f"- {issue}" for issue in error.issues)
            message = (
                f"**生成位置确认失败，共发现 {len(error.issues)} 项问题：**\n\n"
                f"{details}"
            )
        else:
            message = f"**生成位置确认失败：** {error}"
        return (
            message,
            context_id,
            gr.update(value=None, interactive=False),
            message,
            gr.update(visible=False),
        )


def _load_ir_confirmation(
    extraction_file: str | None, extraction_text: str
) -> tuple[Any, ...]:
    try:
        source = _selected_input(extraction_file, extraction_text, "节点①提取产物")
        partial_ir, pending = load_confirmation_artifact(source)
        pending = reconcile_pending_confirmations(partial_ir, pending)
        choices = pending_choices(pending)
        selected = choices[0][1] if choices else None
        return (
            *_group_outputs(partial_ir),
            pending_rows(pending),
            gr.update(choices=choices, value=selected),
            _confirmation_summary(partial_ir, pending),
            pending,
        )
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _parse_correction(text: str) -> Any:
    if not text or not text.strip():
        raise gr.Error("请填写选中待确认项的修正 JSON")
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise gr.Error(
            f"修正内容不是合法 JSON: 第 {error.lineno} 行第 {error.colno} 列"
        ) from error


def _apply_ir_confirmation(
    transactions_text: str,
    field_tables_text: str,
    code_tables_text: str,
    cryptography_text: str,
    communications_text: str,
    pending: list[dict[str, Any]],
    selected_index: str | None,
    correction_text: str,
) -> tuple[Any, ...]:
    try:
        if selected_index in (None, ""):
            raise gr.Error("当前没有可修正的待确认项")
        partial_ir = parse_group_texts(
            dict(
                zip(
                    PREDECISION_GROUPS,
                    (
                        transactions_text,
                        field_tables_text,
                        code_tables_text,
                        cryptography_text,
                        communications_text,
                    ),
                )
            )
        )
        updated, remaining = apply_pending_correction(
            partial_ir,
            pending or [],
            int(selected_index),
            _parse_correction(correction_text),
        )
        choices = pending_choices(remaining)
        selected = choices[0][1] if choices else None
        return (
            *_group_outputs(updated),
            pending_rows(remaining),
            gr.update(choices=choices, value=selected),
            "",
            _confirmation_summary(updated, remaining),
            remaining,
        )
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _pending_task_for_group(
    pending: list[dict[str, Any]], group_name: str, transaction_code: str = ""
) -> str:
    candidates = [
        str(item.get("taskId", ""))
        for item in actionable_pending(pending)
        if str(item.get("taskId", "")).split(":", 1)[0] == group_name
    ]
    if transaction_code:
        exact = f"{group_name}:{transaction_code}"
        if exact in candidates:
            return exact
    return candidates[0] if candidates else group_name


def _confirmation_form_result(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    task_id: str,
) -> tuple[Any, ...]:
    remaining = finalize_pending_group(partial_ir, pending or [], task_id)
    choices = pending_choices(remaining)
    selected = choices[0][1] if choices else None
    still_pending = any(
        str(item.get("taskId", "")).split(":", 1)[0] == task_id.split(":", 1)[0]
        for item in actionable_pending(remaining)
    )
    if still_pending:
        status = "**节点②已保存表单，但自动校验仍有问题。** 请查看待确认清单后调整。"
    elif remaining:
        status = "**节点②已应用当前分组。** 跨组校验已自动执行，请继续完成其余确认项。"
    else:
        status = "**节点②确认完成，跨组校验已自动通过。** 可继续生成和验证。"
    return (
        partial_ir,
        remaining,
        pending_rows(remaining),
        gr.update(choices=choices, value=selected),
        _confirmation_summary(partial_ir, remaining),
        *_group_outputs(partial_ir),
        gr.update(interactive=not remaining),
        status,
    )


def _apply_transaction_confirmation_form(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_transactions: list[str],
    entry_type: str,
) -> tuple[Any, ...]:
    try:
        updated = apply_transaction_form(partial_ir, selected_transactions, entry_type)
        return _confirmation_form_result(updated, pending, "transactions")
    except (ConfirmationFormError, ValueError, TypeError) as error:
        raise _persistent_confirmation_error(error) from error


def _checked_guided_preview(
    group_name: str,
    values: dict[str, Any],
    custom_answers: dict[str, str],
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    validator: Any,
    *,
    active_fields: list[str],
    llm_callable: Any = None,
    additional_ai_fields: set[str] | None = None,
) -> tuple[Any, ...]:
    """Create a read-only draft and validate it through the existing form path."""

    try:
        draft = prepare_group_guidance(
            group_name,
            values,
            custom_answers,
            partial_ir,
            pending or [],
            active_fields=active_fields,
            llm_callable=llm_callable,
        )
        if additional_ai_fields:
            draft["used_ai_fields"] = [
                key
                for key in draft["active_fields"]
                if key in set(draft["used_ai_fields"]) | additional_ai_fields
            ]
        updated_ir = validator(draft["values"])
        summary = render_group_guidance_summary(draft)
        if isinstance(updated_ir, dict):
            summary += _effective_write_preview(group_name, updated_ir)
        return (
            draft,
            summary,
            gr.update(visible=True),
            gr.update(visible=False),
        )
    except (GuidedConfirmationError, ConfirmationFormError, ValueError, TypeError) as error:
        raise _persistent_confirmation_error(error) from error


def _effective_write_preview(group_name: str, updated_ir: dict[str, Any]) -> str:
    """Show values that form defaults or deployment handling expand at commit time."""

    if group_name == "communications":
        lines = ["", "#### 实际写入后的通讯结果", ""]
        for binding in updated_ir.get("communications", []):
            codes = "、".join(binding.get("transactionCodes", [])) or "未知交易"
            if binding.get("entryType") == "HTTP":
                http = binding.get("http", {})
                detail = (
                    f"HTTP {http.get('method', '')} {http.get('endpointPath', '')} "
                    f"({http.get('contentType', '')})"
                ).strip()
            else:
                socket = binding.get("socket", {})
                framing = socket.get("framing", "")
                extra = {
                    "LENGTH_PREFIXED": f"{socket.get('lengthHeaderBytes', '')} 字节长度头",
                    "DELIMITER_TERMINATED": f"分隔符 {socket.get('delimiter', '')!r}",
                    "FIXED_LENGTH": f"固定 {socket.get('fixedLengthBytes', '')} 字节",
                }.get(str(framing), "")
                detail = f"Socket {framing} {extra}".strip()
            lines.append(f"- `{codes}` 将写入：`{detail}`。")
        return "\n" + "\n".join(lines)

    if group_name == "cryptography":
        crypto = updated_ir.get("cryptography", {})
        lines = ["", "#### 实际写入后的加密结果", ""]
        global_reference = crypto.get("globalSwitchReference", {})
        lines.append(
            "- 全局开关引用："
            f"`{global_reference.get('referenceType', '')}:"
            f"{global_reference.get('referenceName', '')}`。"
        )
        for policy in crypto.get("policies", []):
            algorithms = policy.get("algorithms", {})
            enabled_reference = policy.get("enabledReference", {})
            mode = _preview_scalar(algorithms.get("mode"))
            encoding = _preview_scalar(policy.get("ciphertextEncoding"))
            references = "、".join(
                f"{item.get('purpose', '')}="
                f"{item.get('reference', {}).get('referenceType', '')}:"
                f"{item.get('reference', {}).get('referenceName', '')}"
                for item in policy.get("keyReferences", [])
            )
            session_length = _preview_scalar(
                policy.get("sessionKey", {}).get("lengthBytes")
            )
            details = [
                f"方案 {policy.get('schemeId', '')}",
                (
                    "策略开关 "
                    f"{enabled_reference.get('referenceType', '')}:"
                    f"{enabled_reference.get('referenceName', '')}"
                ),
                f"模式 {mode}",
                f"密文编码 {encoding}",
            ]
            if references:
                details.append(f"密钥引用 {references}")
            if session_length:
                details.append(f"会话密钥字节数 {session_length}")
            lines.append(
                f"- `{policy.get('transactionCode', '')}` 将写入："
                + "；".join(details)
                + "。"
            )
        return "\n" + "\n".join(lines)
    return ""


def _preview_scalar(value: Any) -> str:
    if isinstance(value, dict) and value.get("referenceType") == DEPLOYMENT_REFERENCE_TYPE:
        return f"待部署确认({value.get('referenceName', '')})"
    if value in (None, ""):
        return ""
    return str(value)


def _prepare_transaction_confirmation_preview(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_transactions: list[str],
    entry_type: str | None,
    entry_type_custom: str,
    *,
    llm_callable: Any = None,
) -> tuple[Any, ...]:
    values = {
        "selectedTransactions": selected_transactions,
        "entryType": entry_type,
    }
    return _checked_guided_preview(
        "transactions",
        values,
        {"entryType": entry_type_custom},
        partial_ir,
        pending,
        lambda resolved: apply_transaction_form(
            partial_ir,
            resolved["selectedTransactions"],
            resolved["entryType"],
        ),
        active_fields=["selectedTransactions", "entryType"],
        llm_callable=llm_callable,
    )


def _confirm_transaction_guidance(
    draft: dict[str, Any],
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
) -> tuple[Any, ...]:
    try:
        values = validated_group_guidance_values(
            draft, "transactions", partial_ir, pending or []
        )
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error

    result = _apply_transaction_confirmation_form(
        partial_ir,
        pending,
        values["selectedTransactions"],
        values["entryType"],
    )
    return (
        *result,
        {},
        gr.update(visible=False),
        gr.update(visible=True),
        "",
        gr.update(value=""),
    )


def _apply_field_confirmation_form(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    transaction_code: str,
    direction: str,
    field_name: str,
    description: str,
    document_type: str,
    target_type: str,
    required: bool,
    length: Any,
    precision: Any,
    scale: Any,
    item_type: str | None,
    note: str,
    code_dimension: str,
    format_hint: str,
    create_empty_table: bool,
) -> tuple[Any, ...]:
    try:
        updated = apply_field_form(
            partial_ir,
            transaction_code,
            direction,
            field_name,
            description,
            document_type,
            target_type,
            required,
            length=length,
            precision=precision,
            scale=scale,
            item_type=item_type,
            note=note,
            code_dimension=code_dimension,
            format_hint=format_hint,
            create_empty_table=create_empty_table,
        )
        task_id = _pending_task_for_group(pending, "fieldTables", transaction_code)
        return _confirmation_form_result(updated, pending, task_id)
    except (ConfirmationFormError, ValueError, TypeError) as error:
        raise _persistent_confirmation_error(error) from error


def _prepare_field_confirmation_preview(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    transaction_code: str,
    direction: str,
    field_name: str,
    description: str,
    document_type: str,
    target_type: str | None,
    target_type_custom: str,
    required: bool,
    required_custom: str,
    length: Any,
    length_custom: str,
    precision: Any,
    precision_custom: str,
    scale: Any,
    scale_custom: str,
    item_type: str | None,
    item_type_custom: str,
    note: str,
    code_dimension: str,
    format_hint: str,
    create_empty_table: bool,
    *,
    llm_callable: Any = None,
) -> tuple[Any, ...]:
    discriminator_ai_fields: set[str] = set()
    try:
        if str(target_type_custom or "").strip():
            target_type_draft = prepare_group_guidance(
                "fieldTables",
                {"targetType": target_type},
                {"targetType": target_type_custom},
                partial_ir,
                pending or [],
                active_fields=["targetType"],
                llm_callable=llm_callable,
            )
            target_type = target_type_draft["values"]["targetType"]
            target_type_custom = ""
            discriminator_ai_fields.add("targetType")
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error

    values = {
        "transactionCode": transaction_code,
        "direction": direction,
        "fieldName": field_name,
        "description": description,
        "documentType": document_type,
        "targetType": target_type,
        "required": required,
        "length": length,
        "precision": precision,
        "scale": scale,
        "itemType": item_type,
        "note": note,
        "codeDimension": code_dimension,
        "formatHint": format_hint,
        "createEmptyTable": create_empty_table,
    }
    custom = {
        "targetType": target_type_custom,
        "required": required_custom,
        "length": length_custom,
        "precision": precision_custom,
        "scale": scale_custom,
        "itemType": item_type_custom,
    }

    def validate(resolved: dict[str, Any]) -> dict[str, Any]:
        return apply_field_form(
            partial_ir,
            resolved["transactionCode"],
            resolved["direction"],
            resolved["fieldName"],
            resolved["description"],
            resolved["documentType"],
            resolved["targetType"],
            resolved["required"],
            length=resolved["length"],
            precision=resolved["precision"],
            scale=resolved["scale"],
            item_type=resolved["itemType"],
            note=resolved["note"],
            code_dimension=resolved["codeDimension"],
            format_hint=resolved["formatHint"],
            create_empty_table=resolved["createEmptyTable"],
        )

    active_fields = ["transactionCode", "direction", "createEmptyTable"]
    if not create_empty_table:
        active_fields.extend(
            [
                "fieldName",
                "description",
                "documentType",
                "targetType",
                "required",
            ]
        )
        for key, value, answer in (
            ("length", length, length_custom),
            ("precision", precision, precision_custom),
            ("scale", scale, scale_custom),
            ("note", note, ""),
            ("codeDimension", code_dimension, ""),
            ("formatHint", format_hint, ""),
        ):
            if value not in (None, "") or str(answer or "").strip():
                active_fields.append(key)
        if target_type == "ARRAY" or str(item_type_custom or "").strip():
            active_fields.append("itemType")
    custom = {key: value for key, value in custom.items() if key in active_fields}
    return _checked_guided_preview(
        "fieldTables",
        values,
        custom,
        partial_ir,
        pending,
        validate,
        active_fields=active_fields,
        llm_callable=llm_callable,
        additional_ai_fields=discriminator_ai_fields,
    )


def _confirm_field_guidance(
    draft: dict[str, Any],
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
) -> tuple[Any, ...]:
    try:
        values = validated_group_guidance_values(
            draft, "fieldTables", partial_ir, pending or []
        )
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error
    result = _apply_field_confirmation_form(
        partial_ir,
        pending,
        values["transactionCode"],
        values["direction"],
        values["fieldName"],
        values["description"],
        values["documentType"],
        values["targetType"],
        values["required"],
        values["length"],
        values["precision"],
        values["scale"],
        values["itemType"],
        values["note"],
        values["codeDimension"],
        values["formatHint"],
        values["createEmptyTable"],
    )
    return (
        *result,
        {},
        gr.update(visible=False),
        gr.update(visible=True),
        "",
        *[gr.update(value="") for _ in range(6)],
    )


def _apply_code_confirmation_form(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_table: str,
    code_set_id: str,
    dimension_name: str,
    dimension_description: str,
    code_set_role: str,
    scope: str,
    selected_transactions: list[str],
    value_rows: Any,
) -> tuple[Any, ...]:
    try:
        updated = apply_code_table_form(
            partial_ir,
            selected_table,
            code_set_id,
            dimension_name,
            dimension_description,
            code_set_role,
            scope,
            selected_transactions,
            value_rows,
        )
        return _confirmation_form_result(updated, pending, "codeTables")
    except (ConfirmationFormError, ValueError, TypeError) as error:
        raise _persistent_confirmation_error(error) from error


def _prepare_code_confirmation_preview(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_table: str,
    code_set_id: str,
    dimension_name: str,
    dimension_description: str,
    code_set_role: str | None,
    code_set_role_custom: str,
    scope: str | None,
    scope_custom: str,
    selected_transactions: list[str],
    value_rows: Any,
    *,
    llm_callable: Any = None,
) -> tuple[Any, ...]:
    discriminator_ai_fields: set[str] = set()
    try:
        if str(scope_custom or "").strip():
            scope_draft = prepare_group_guidance(
                "codeTables",
                {"scope": scope},
                {"scope": scope_custom},
                partial_ir,
                pending or [],
                active_fields=["scope"],
                llm_callable=llm_callable,
            )
            scope = scope_draft["values"]["scope"]
            scope_custom = ""
            discriminator_ai_fields.add("scope")
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error

    values = {
        "selectedTable": selected_table,
        "codeSetId": code_set_id,
        "dimensionName": dimension_name,
        "dimensionDescription": dimension_description,
        "codeSetRole": code_set_role,
        "scope": scope,
        "selectedTransactions": selected_transactions,
        "values": value_rows,
    }

    def validate(resolved: dict[str, Any]) -> dict[str, Any]:
        return apply_code_table_form(
            partial_ir,
            resolved["selectedTable"],
            resolved["codeSetId"],
            resolved["dimensionName"],
            resolved["dimensionDescription"],
            resolved["codeSetRole"],
            resolved["scope"],
            resolved["selectedTransactions"],
            resolved["values"],
        )

    active_fields = [
        "selectedTable",
        "codeSetId",
        "dimensionName",
        "dimensionDescription",
        "codeSetRole",
        "scope",
        "values",
    ]
    if scope == "TRANSACTION":
        active_fields.append("selectedTransactions")
    return _checked_guided_preview(
        "codeTables",
        values,
        {"codeSetRole": code_set_role_custom, "scope": scope_custom},
        partial_ir,
        pending,
        validate,
        active_fields=active_fields,
        llm_callable=llm_callable,
        additional_ai_fields=discriminator_ai_fields,
    )


def _confirm_code_guidance(
    draft: dict[str, Any],
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
) -> tuple[Any, ...]:
    try:
        values = validated_group_guidance_values(
            draft, "codeTables", partial_ir, pending or []
        )
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error
    result = _apply_code_confirmation_form(
        partial_ir,
        pending,
        values["selectedTable"],
        values["codeSetId"],
        values["dimensionName"],
        values["dimensionDescription"],
        values["codeSetRole"],
        values["scope"],
        values["selectedTransactions"],
        values["values"],
    )
    return (
        *result,
        {},
        gr.update(visible=False),
        gr.update(visible=True),
        "",
        gr.update(value=""),
        gr.update(value=""),
    )


def _apply_crypto_confirmation_form(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_transactions: list[str],
    global_reference_type: str,
    global_reference_name: str,
    scheme_id: str,
    enabled_reference_type: str,
    enabled_reference_name: str,
    mode: str,
    ciphertext_encoding: str,
    key_reference_type: str,
    peer_public_key_name: str,
    self_private_key_name: str,
    static_symmetric_key_name: str,
    session_key_length: Any,
    use_deployment_placeholders: bool = False,
) -> tuple[Any, ...]:
    try:
        updated = apply_crypto_form(
            partial_ir,
            selected_transactions,
            global_reference_type,
            global_reference_name,
            scheme_id,
            enabled_reference_type,
            enabled_reference_name,
            mode,
            ciphertext_encoding,
            key_reference_type,
            peer_public_key_name,
            self_private_key_name,
            static_symmetric_key_name,
            session_key_length,
            use_deployment_placeholders,
        )
        return _confirmation_form_result(updated, pending, "cryptography")
    except (ConfirmationFormError, ValueError, TypeError) as error:
        raise _persistent_confirmation_error(error) from error


def _prepare_crypto_confirmation_preview(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_transactions: list[str],
    global_reference_type: str | None,
    global_reference_type_custom: str,
    global_reference_name: str,
    scheme_id: str | None,
    scheme_custom: str,
    enabled_reference_type: str | None,
    enabled_reference_type_custom: str,
    enabled_reference_name: str,
    mode_choice: str | None,
    mode_custom: str,
    encoding_choice: str | None,
    encoding_custom: str,
    key_reference_type: str | None,
    key_reference_type_custom: str,
    peer_public_key_name: str,
    self_private_key_name: str,
    static_symmetric_key_name: str,
    session_key_length: Any,
    session_key_length_custom: str,
    use_deployment_placeholders: bool = False,
    *,
    llm_callable: Any = None,
) -> tuple[Any, ...]:
    """Preview every crypto value; no live control is read again at commit time."""

    discriminator_ai_fields: set[str] = set()
    try:
        discriminator_values = {
            "globalReferenceType": global_reference_type,
            "schemeId": scheme_id,
            "enabledReferenceType": enabled_reference_type,
            "keyReferenceType": key_reference_type,
        }
        discriminator_custom = {
            "globalReferenceType": global_reference_type_custom,
            "schemeId": scheme_custom,
            "enabledReferenceType": enabled_reference_type_custom,
            "keyReferenceType": key_reference_type_custom,
        }
        discriminator_ai_fields = {
            key
            for key, answer in discriminator_custom.items()
            if str(answer or "").strip()
        }
        if discriminator_ai_fields:
            discriminator_draft = prepare_group_guidance(
                "cryptography",
                {
                    key: discriminator_values[key]
                    for key in discriminator_ai_fields
                },
                {
                    key: discriminator_custom[key]
                    for key in discriminator_ai_fields
                },
                partial_ir,
                pending or [],
                active_fields=list(discriminator_ai_fields),
                llm_callable=llm_callable,
            )
            resolved_discriminators = discriminator_draft["values"]
            global_reference_type = resolved_discriminators.get(
                "globalReferenceType", global_reference_type
            )
            scheme_id = resolved_discriminators.get("schemeId", scheme_id)
            enabled_reference_type = resolved_discriminators.get(
                "enabledReferenceType", enabled_reference_type
            )
            key_reference_type = resolved_discriminators.get(
                "keyReferenceType", key_reference_type
            )
            global_reference_type_custom = ""
            scheme_custom = ""
            enabled_reference_type_custom = ""
            key_reference_type_custom = ""
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error

    if use_deployment_placeholders:
        if not str(global_reference_name or "").strip():
            global_reference_type = DEPLOYMENT_REFERENCE_TYPE
        if not str(enabled_reference_name or "").strip():
            enabled_reference_type = DEPLOYMENT_REFERENCE_TYPE
        if scheme_id == "ENVELOPE_SM2_SM4":
            if not (
                str(peer_public_key_name or "").strip()
                and str(self_private_key_name or "").strip()
            ):
                key_reference_type = DEPLOYMENT_REFERENCE_TYPE
            mode_choice = mode_choice or PLATFORM_DEFAULT
            encoding_choice = encoding_choice or PLATFORM_DEFAULT
            session_key_length = session_key_length or PLATFORM_DEFAULT
        elif scheme_id == "STATIC_SM4_ECB":
            if not str(static_symmetric_key_name or "").strip():
                key_reference_type = DEPLOYMENT_REFERENCE_TYPE
            mode_choice = "ECB"
            encoding_choice = encoding_choice or PLATFORM_DEFAULT

    values = {
        "selectedTransactions": selected_transactions,
        "globalReferenceType": global_reference_type,
        "globalReferenceName": global_reference_name,
        "schemeId": scheme_id,
        "enabledReferenceType": enabled_reference_type,
        "enabledReferenceName": enabled_reference_name,
        "mode": mode_choice,
        "ciphertextEncoding": encoding_choice,
        "keyReferenceType": key_reference_type,
        "peerPublicKeyName": peer_public_key_name,
        "selfPrivateKeyName": self_private_key_name,
        "staticSymmetricKeyName": static_symmetric_key_name,
        "sessionKeyLength": session_key_length,
        "useDeploymentPlaceholders": use_deployment_placeholders,
    }
    custom = {
        "globalReferenceType": global_reference_type_custom,
        "schemeId": scheme_custom,
        "enabledReferenceType": enabled_reference_type_custom,
        "mode": mode_custom,
        "ciphertextEncoding": encoding_custom,
        "keyReferenceType": key_reference_type_custom,
        "sessionKeyLength": session_key_length_custom,
    }

    def validate(resolved: dict[str, Any]) -> dict[str, Any]:
        return apply_crypto_form(
            partial_ir,
            resolved["selectedTransactions"],
            resolved["globalReferenceType"],
            resolved["globalReferenceName"],
            resolved["schemeId"],
            resolved["enabledReferenceType"],
            resolved["enabledReferenceName"],
            resolved["mode"],
            resolved["ciphertextEncoding"],
            resolved["keyReferenceType"],
            resolved["peerPublicKeyName"],
            resolved["selfPrivateKeyName"],
            resolved["staticSymmetricKeyName"],
            resolved["sessionKeyLength"],
            resolved["useDeploymentPlaceholders"],
        )

    active_fields = [
        "selectedTransactions",
        "schemeId",
        "useDeploymentPlaceholders",
    ]
    active_fields.extend(["globalReferenceType", "enabledReferenceType"])
    if global_reference_type != DEPLOYMENT_REFERENCE_TYPE:
        active_fields.append("globalReferenceName")
    if enabled_reference_type != DEPLOYMENT_REFERENCE_TYPE:
        active_fields.append("enabledReferenceName")
    if scheme_id != "NONE":
        active_fields.extend(["mode", "ciphertextEncoding", "keyReferenceType"])
    if scheme_id == "ENVELOPE_SM2_SM4":
        if key_reference_type != DEPLOYMENT_REFERENCE_TYPE:
            active_fields.extend(["peerPublicKeyName", "selfPrivateKeyName"])
        active_fields.append("sessionKeyLength")
    elif scheme_id == "STATIC_SM4_ECB":
        if key_reference_type != DEPLOYMENT_REFERENCE_TYPE:
            active_fields.append("staticSymmetricKeyName")
    custom = {key: value for key, value in custom.items() if key in active_fields}
    return _checked_guided_preview(
        "cryptography",
        values,
        custom,
        partial_ir,
        pending,
        validate,
        active_fields=active_fields,
        llm_callable=llm_callable,
        additional_ai_fields=discriminator_ai_fields,
    )


def _confirm_crypto_guidance(
    draft: dict[str, Any],
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
) -> tuple[Any, ...]:
    """Write only the exact values that the user reviewed in the draft."""

    try:
        values = validated_group_guidance_values(
            draft, "cryptography", partial_ir, pending or []
        )
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error
    result = _apply_crypto_confirmation_form(
        partial_ir,
        pending,
        values["selectedTransactions"],
        values["globalReferenceType"],
        values["globalReferenceName"],
        values["schemeId"],
        values["enabledReferenceType"],
        values["enabledReferenceName"],
        values["mode"],
        values["ciphertextEncoding"],
        values["keyReferenceType"],
        values["peerPublicKeyName"],
        values["selfPrivateKeyName"],
        values["staticSymmetricKeyName"],
        values["sessionKeyLength"],
        values["useDeploymentPlaceholders"],
    )
    return (
        *result,
        {},
        gr.update(visible=False),
        gr.update(visible=True),
        "",
        *[gr.update(value="") for _ in range(7)],
    )


def _reset_crypto_guidance(scheme_id: str | None = None) -> tuple[Any, ...]:
    """Invalidate any preview when a new upload or crypto scheme changes."""

    enabled = scheme_id != "NONE"
    return (
        {},
        gr.update(visible=True),
        gr.update(visible=False),
        "",
        gr.update(value=""),
        gr.update(value=""),
        gr.update(value=""),
        gr.update(value="", interactive=True),
        gr.update(value="", interactive=enabled),
        gr.update(value=""),
        gr.update(value="", interactive=scheme_id == "ENVELOPE_SM2_SM4"),
    )


def _edit_crypto_guidance() -> tuple[Any, ...]:
    """Discard the preview and return to the two guided questions."""

    return (
        {},
        gr.update(visible=False),
        gr.update(visible=True),
        "",
    )


def _apply_communication_confirmation_form(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_transactions: list[str],
    entry_type: str,
    message_format: str,
    character_encoding: str,
    routing_strategy: str,
    endpoint_template: str,
    content_type: str,
    framing: str,
    transaction_code_field: str,
    length_header_bytes: Any,
    delimiter: str,
    fixed_length_bytes: Any,
) -> tuple[Any, ...]:
    try:
        updated = apply_communication_form(
            partial_ir,
            selected_transactions,
            entry_type,
            message_format,
            character_encoding,
            routing_strategy,
            endpoint_template=endpoint_template,
            content_type=content_type,
            framing=framing,
            transaction_code_field=transaction_code_field,
            length_header_bytes=length_header_bytes,
            delimiter=delimiter,
            fixed_length_bytes=fixed_length_bytes,
        )
        return _confirmation_form_result(updated, pending, "communications")
    except (ConfirmationFormError, ValueError, TypeError) as error:
        raise _persistent_confirmation_error(error) from error


def _prepare_communication_confirmation_preview(
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
    selected_transactions: list[str],
    entry_type: str | None,
    entry_type_custom: str,
    message_format: str | None,
    message_format_custom: str,
    character_encoding: str | None,
    character_encoding_custom: str,
    routing_strategy: str | None,
    routing_strategy_custom: str,
    endpoint_template: str,
    endpoint_template_custom: str,
    content_type: str | None,
    content_type_custom: str,
    framing: str | None,
    framing_custom: str,
    transaction_code_field: str,
    transaction_code_field_custom: str,
    length_header_bytes: Any,
    length_header_bytes_custom: str,
    delimiter: str,
    delimiter_custom: str,
    fixed_length_bytes: Any,
    fixed_length_bytes_custom: str,
    *,
    llm_callable: Any = None,
) -> tuple[Any, ...]:
    discriminator_ai_fields: set[str] = set()
    try:
        if str(entry_type_custom or "").strip():
            entry_draft = prepare_group_guidance(
                "communications",
                {"entryType": entry_type},
                {"entryType": entry_type_custom},
                partial_ir,
                pending or [],
                active_fields=["entryType"],
                llm_callable=llm_callable,
            )
            entry_type = entry_draft["values"]["entryType"]
            entry_type_custom = ""
            discriminator_ai_fields.add("entryType")
        if entry_type == "SOCKET" and str(framing_custom or "").strip():
            framing_draft = prepare_group_guidance(
                "communications",
                {"framing": framing},
                {"framing": framing_custom},
                partial_ir,
                pending or [],
                active_fields=["framing"],
                llm_callable=llm_callable,
            )
            framing = framing_draft["values"]["framing"]
            framing_custom = ""
            discriminator_ai_fields.add("framing")
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error

    if (
        entry_type == "HTTP"
        and not str(endpoint_template or "").strip()
        and not str(endpoint_template_custom or "").strip()
    ):
        endpoint_template = DEFAULT_HTTP_ENDPOINT_TEMPLATE

    values = {
        "selectedTransactions": selected_transactions,
        "entryType": entry_type,
        "messageFormat": message_format,
        "characterEncoding": character_encoding,
        "routingStrategy": routing_strategy,
        "endpointTemplate": endpoint_template,
        "contentType": content_type,
        "framing": framing,
        "transactionCodeField": transaction_code_field,
        "lengthHeaderBytes": length_header_bytes,
        "delimiter": delimiter,
        "fixedLengthBytes": fixed_length_bytes,
    }
    custom = {
        "entryType": entry_type_custom,
        "messageFormat": message_format_custom,
        "characterEncoding": character_encoding_custom,
        "routingStrategy": routing_strategy_custom,
        "endpointTemplate": endpoint_template_custom,
        "contentType": content_type_custom,
        "framing": framing_custom,
        "transactionCodeField": transaction_code_field_custom,
        "lengthHeaderBytes": length_header_bytes_custom,
        "delimiter": delimiter_custom,
        "fixedLengthBytes": fixed_length_bytes_custom,
    }

    def validate(resolved: dict[str, Any]) -> dict[str, Any]:
        return apply_communication_form(
            partial_ir,
            resolved["selectedTransactions"],
            resolved["entryType"],
            resolved["messageFormat"],
            resolved["characterEncoding"],
            resolved["routingStrategy"],
            endpoint_template=resolved["endpointTemplate"],
            content_type=resolved["contentType"],
            framing=resolved["framing"],
            transaction_code_field=resolved["transactionCodeField"],
            length_header_bytes=resolved["lengthHeaderBytes"],
            delimiter=resolved["delimiter"],
            fixed_length_bytes=resolved["fixedLengthBytes"],
        )

    active_fields = [
        "selectedTransactions",
        "entryType",
        "messageFormat",
        "characterEncoding",
        "routingStrategy",
    ]
    if entry_type == "HTTP":
        active_fields.extend(["endpointTemplate", "contentType"])
    elif entry_type == "SOCKET":
        active_fields.extend(["framing", "transactionCodeField"])
        active_fields.extend(
            {
                "LENGTH_PREFIXED": ["lengthHeaderBytes"],
                "DELIMITER_TERMINATED": ["delimiter"],
                "FIXED_LENGTH": ["fixedLengthBytes"],
            }.get(str(framing), [])
        )
    custom = {key: value for key, value in custom.items() if key in active_fields}
    return _checked_guided_preview(
        "communications",
        values,
        custom,
        partial_ir,
        pending,
        validate,
        active_fields=active_fields,
        llm_callable=llm_callable,
        additional_ai_fields=discriminator_ai_fields,
    )


def _confirm_communication_guidance(
    draft: dict[str, Any],
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
) -> tuple[Any, ...]:
    try:
        values = validated_group_guidance_values(
            draft, "communications", partial_ir, pending or []
        )
    except GuidedConfirmationError as error:
        raise _persistent_confirmation_error(error) from error
    result = _apply_communication_confirmation_form(
        partial_ir,
        pending,
        values["selectedTransactions"],
        values["entryType"],
        values["messageFormat"],
        values["characterEncoding"],
        values["routingStrategy"],
        values["endpointTemplate"],
        values["contentType"],
        values["framing"],
        values["transactionCodeField"],
        values["lengthHeaderBytes"],
        values["delimiter"],
        values["fixedLengthBytes"],
    )
    return (
        *result,
        {},
        gr.update(visible=False),
        gr.update(visible=True),
        "",
        *[gr.update(value="") for _ in range(11)],
    )


def _reset_group_guidance(custom_count: int) -> tuple[Any, ...]:
    return (
        {},
        gr.update(visible=True),
        gr.update(visible=False),
        "",
        *[gr.update(value="") for _ in range(custom_count)],
    )


def _edit_group_guidance() -> tuple[Any, ...]:
    return ({}, gr.update(visible=False), gr.update(visible=True), "")


def _pending_groups(pending: list[dict[str, Any]]) -> set[str]:
    return {
        str(item.get("taskId", "")).split(":", 1)[0]
        for item in actionable_pending(pending)
    }


def _refresh_confirmation_panels(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> tuple[Any, ...]:
    groups = _pending_groups(pending or [])
    cross = next(
        (
            item
            for item in pending or []
            if item.get("taskId") == "crossGroupValidation"
        ),
        None,
    )
    cross_text = (
        "**跨组校验等待中。** " + str(cross.get("reason", ""))
        if cross
        else "**跨组校验已自动通过。**"
    )
    return (
        gr.update(visible="transactions" in groups),
        gr.update(visible="fieldTables" in groups),
        gr.update(visible="codeTables" in groups),
        gr.update(visible="cryptography" in groups),
        gr.update(visible="communications" in groups),
        gr.update(value=cross_text, visible=bool(pending)),
    )


def _field_for_pending(
    partial_ir: dict[str, Any], transaction_code: str, direction: str | None = None
) -> tuple[dict[str, Any], str]:
    table = next(
        (
            item
            for item in partial_ir.get("fieldTables", [])
            if item.get("transactionCode") == transaction_code
        ),
        {},
    )
    directions = (
        ((direction, "requestFields" if direction == "REQUEST" else "responseFields"),)
        if direction in {"REQUEST", "RESPONSE"}
        else (("REQUEST", "requestFields"), ("RESPONSE", "responseFields"))
    )
    fallback: tuple[dict[str, Any], str] | None = None
    for current_direction, field_key in directions:
        fields = [item for item in table.get(field_key, []) if isinstance(item, dict)]
        if fields and fallback is None:
            fallback = (fields[0], current_direction)
        for field in fields:
            field_type = field.get("type")
            target_type = (
                field_type.get("targetType") if isinstance(field_type, dict) else None
            )
            if target_type not in FIELD_TARGET_TYPES:
                return field, current_direction
    return fallback or ({}, direction or "REQUEST")


def _first_code_table_for_pending(partial_ir: dict[str, Any]) -> dict[str, Any]:
    tables = [
        item for item in partial_ir.get("codeTables", []) if isinstance(item, dict)
    ]
    return next(
        (table for table in tables if validate_group("codeTables", [table])),
        tables[0] if tables else {},
    )


def _field_form_updates(
    partial_ir: dict[str, Any], transaction_code: str, direction: str
) -> tuple[Any, ...]:
    field, _ = _field_for_pending(partial_ir or {}, transaction_code, direction)
    field_type = field.get("type", {}) if isinstance(field, dict) else {}
    target_type = field_type.get("targetType")
    return (
        gr.update(value=field.get("name", "")),
        gr.update(value=field.get("description", "")),
        gr.update(value=field_type.get("documentType", "")),
        gr.update(
            choices=list(FIELD_TARGET_TYPES),
            value=target_type if target_type in FIELD_TARGET_TYPES else None,
        ),
        gr.update(value=bool(field.get("required", False))),
        gr.update(value=field_type.get("length")),
        gr.update(value=field_type.get("precision")),
        gr.update(value=field_type.get("scale")),
        gr.update(
            choices=list(FIELD_ITEM_TYPES),
            value=(
                field_type.get("itemType")
                if field_type.get("itemType") in FIELD_ITEM_TYPES
                else None
            ),
            visible=target_type == "ARRAY",
        ),
        gr.update(value=field.get("note", "")),
        gr.update(value=field.get("codeDimension", "")),
        gr.update(value=field.get("formatHint", "")),
        gr.update(value=not bool(field)),
    )


def _code_table_form_updates(
    partial_ir: dict[str, Any], selected_table: str
) -> tuple[Any, ...]:
    table = next(
        (
            item
            for item in (partial_ir or {}).get("codeTables", [])
            if isinstance(item, dict) and item.get("codeSetId") == selected_table
        ),
        {},
    )
    scope = table.get("scope")
    return (
        gr.update(value=table.get("codeSetId", "")),
        gr.update(value=table.get("dimensionName", "")),
        gr.update(value=table.get("dimensionDescription", "")),
        gr.update(value=table.get("codeSetRole")),
        gr.update(value=scope),
        gr.update(
            choices=transaction_codes(partial_ir or {}),
            value=table.get("transactionCodes", []),
            visible=scope == "TRANSACTION",
        ),
        gr.update(
            value=[
                [item.get("code", ""), item.get("meaning", "")]
                for item in table.get("values", [])
                if isinstance(item, dict)
            ]
        ),
    )


def _is_deployment_reference(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("referenceType") == DEPLOYMENT_REFERENCE_TYPE
    )


def _crypto_is_fully_deferred(
    global_reference: dict[str, Any], policy: dict[str, Any]
) -> bool:
    if not policy or not _is_deployment_reference(global_reference):
        return False
    values: list[Any] = [policy.get("enabledReference")]
    values.extend(
        item.get("reference")
        for item in policy.get("keyReferences", [])
        if isinstance(item, dict)
    )
    scheme = policy.get("schemeId")
    if scheme == "ENVELOPE_SM2_SM4":
        values.extend(
            [
                policy.get("algorithms", {}).get("mode"),
                policy.get("ciphertextEncoding"),
                policy.get("sessionKey", {}).get("lengthBytes"),
            ]
        )
    elif scheme == "STATIC_SM4_ECB":
        values.append(policy.get("ciphertextEncoding"))
    return bool(values) and all(_is_deployment_reference(value) for value in values)


def _initialize_confirmation_forms(
    partial_ir: dict[str, Any], pending: list[dict[str, Any]]
) -> tuple[Any, ...]:
    codes = transaction_codes(partial_ir or {})
    groups = _pending_groups(pending or [])
    field_task = next(
        (
            str(item.get("taskId", ""))
            for item in actionable_pending(pending or [])
            if str(item.get("taskId", "")).startswith("fieldTables")
        ),
        "",
    )
    field_transaction = (
        field_task.split(":", 1)[1]
        if ":" in field_task and field_task.split(":", 1)[1] in codes
        else (codes[0] if codes else None)
    )
    field, field_direction = (
        _field_for_pending(partial_ir, field_transaction)
        if field_transaction
        else ({}, "REQUEST")
    )
    field_type = field.get("type", {}) if isinstance(field, dict) else {}
    field_target_type = field_type.get("targetType")

    code_tables = [
        item for item in partial_ir.get("codeTables", []) if isinstance(item, dict)
    ]
    code_table = (
        _first_code_table_for_pending(partial_ir)
        if code_tables and "codeTables" in groups
        else {}
    )
    code_target_choices = [
        (str(item.get("codeSetId", "")), str(item.get("codeSetId", "")))
        for item in code_tables
        if item.get("codeSetId")
    ]
    code_target_choices.append(("新增码表", "__new__"))
    selected_code_table = code_table.get("codeSetId") if code_table else "__new__"
    code_rows = [
        [item.get("code", ""), item.get("meaning", "")]
        for item in code_table.get("values", [])
        if isinstance(item, dict)
    ]

    def common_value(values: list[Any], default: Any = None) -> Any:
        if not values:
            return default
        first = values[0]
        return first if all(value == first for value in values[1:]) else default

    crypto = partial_ir.get("cryptography", {})
    policies = [
        item for item in crypto.get("policies", []) if isinstance(item, dict)
    ]

    def common_key_reference(purpose: str) -> dict[str, Any]:
        values: list[dict[str, Any]] = []
        for item in policies:
            reference = next(
                (
                    key_item.get("reference", {})
                    for key_item in item.get("keyReferences", [])
                    if isinstance(key_item, dict)
                    and key_item.get("purpose") == purpose
                ),
                {},
            )
            values.append(reference if isinstance(reference, dict) else {})
        return common_value(values, {})

    policy = {
        "schemeId": common_value([item.get("schemeId") for item in policies]),
        "enabledReference": common_value(
            [item.get("enabledReference", {}) for item in policies], {}
        ),
        "algorithms": {
            "mode": common_value(
                [item.get("algorithms", {}).get("mode") for item in policies]
            )
        },
        "ciphertextEncoding": common_value(
            [item.get("ciphertextEncoding") for item in policies]
        ),
        "sessionKey": {
            "lengthBytes": common_value(
                [item.get("sessionKey", {}).get("lengthBytes") for item in policies]
            )
        },
        "keyReferences": [
            {"purpose": purpose, "reference": common_key_reference(purpose)}
            for purpose in (
                "PEER_PUBLIC_KEY",
                "SELF_PRIVATE_KEY",
                "STATIC_SYMMETRIC_KEY",
            )
        ],
    }
    global_reference = crypto.get("globalSwitchReference", {})
    enabled_reference = policy.get("enabledReference", {})
    references = {
        item.get("purpose"): item.get("reference", {})
        for item in policy.get("keyReferences", [])
        if isinstance(item, dict)
    }
    peer_reference = references.get("PEER_PUBLIC_KEY", {})
    self_reference = references.get("SELF_PRIVATE_KEY", {})
    static_reference = references.get("STATIC_SYMMETRIC_KEY", {})
    key_reference_type = next(
        (
            item.get("referenceType")
            for item in (peer_reference, self_reference, static_reference)
            if item.get("referenceType")
        ),
        "SECRET_ALIAS",
    )

    communication_bindings = [
        item
        for item in partial_ir.get("communications", [])
        if isinstance(item, dict)
    ]
    communication = {
        field: common_value([item.get(field) for item in communication_bindings])
        for field in (
            "entryType",
            "messageFormat",
            "characterEncoding",
            "routingStrategy",
        )
    }

    def common_binding_detail(section: str, field: str) -> Any:
        values = []
        for item in communication_bindings:
            detail = item.get(section, {})
            values.append(detail.get(field) if isinstance(detail, dict) else None)
        return common_value(values)

    communication["http"] = {
        field: common_binding_detail("http", field)
        for field in ("endpointPath", "contentType")
    }
    communication["socket"] = {
        field: common_binding_detail("socket", field)
        for field in (
            "framing",
            "transactionCodeField",
            "lengthHeaderBytes",
            "delimiter",
            "fixedLengthBytes",
        )
    }
    http = communication.get("http", {})
    socket = communication.get("socket", {})
    transaction_entry_types = {
        item.get("entryType")
        for item in partial_ir.get("transactions", [])
        if isinstance(item, dict) and item.get("entryType") in ENTRY_TYPES
    }
    transaction_entry_type = (
        next(iter(transaction_entry_types))
        if len(transaction_entry_types) == 1
        else None
    )
    crypto_scheme = policy.get("schemeId")
    if crypto_scheme not in CRYPTO_SCHEMES:
        crypto_scheme = None
    crypto_mode = policy.get("algorithms", {}).get("mode")
    if _is_deployment_reference(crypto_mode):
        crypto_mode = PLATFORM_DEFAULT
    if crypto_mode not in CRYPTO_MODES:
        crypto_mode = None
    ciphertext_encoding = policy.get("ciphertextEncoding")
    if _is_deployment_reference(ciphertext_encoding):
        ciphertext_encoding = PLATFORM_DEFAULT
    if ciphertext_encoding not in CIPHERTEXT_ENCODINGS:
        ciphertext_encoding = None
    session_key_length = policy.get("sessionKey", {}).get("lengthBytes")
    if _is_deployment_reference(session_key_length):
        session_key_length = PLATFORM_DEFAULT
    crypto_fully_deferred = bool(policies) and all(
        _crypto_is_fully_deferred(global_reference, item) for item in policies
    )
    communication_entry_type = communication.get("entryType")
    if communication_entry_type not in ENTRY_TYPES:
        communication_entry_type = None
    socket_framing = socket.get("framing")
    return (
        gr.update(choices=codes, value=codes),
        gr.update(value=transaction_entry_type),
        gr.update(choices=codes, value=field_transaction),
        gr.update(value=field_direction),
        gr.update(value=field.get("name", "")),
        gr.update(value=field.get("description", "")),
        gr.update(value=field_type.get("documentType", "")),
        gr.update(
            choices=list(FIELD_TARGET_TYPES),
            value=(
                field_target_type if field_target_type in FIELD_TARGET_TYPES else None
            ),
        ),
        gr.update(value=bool(field.get("required", False))),
        gr.update(value=field_type.get("length")),
        gr.update(value=field_type.get("precision")),
        gr.update(value=field_type.get("scale")),
        gr.update(
            choices=list(FIELD_ITEM_TYPES),
            value=(
                field_type.get("itemType")
                if field_type.get("itemType") in FIELD_ITEM_TYPES
                else None
            ),
            visible=field_target_type == "ARRAY",
        ),
        gr.update(value=field.get("note", "")),
        gr.update(value=field.get("codeDimension", "")),
        gr.update(value=field.get("formatHint", "")),
        gr.update(value=not bool(field)),
        gr.update(choices=code_target_choices, value=selected_code_table),
        gr.update(value=code_table.get("codeSetId", "")),
        gr.update(value=code_table.get("dimensionName", "")),
        gr.update(value=code_table.get("dimensionDescription", "")),
        gr.update(choices=list(CODE_SET_ROLES), value=code_table.get("codeSetRole")),
        gr.update(choices=list(CODE_SCOPES), value=code_table.get("scope")),
        gr.update(
            choices=codes,
            value=code_table.get("transactionCodes", []),
            visible=code_table.get("scope") == "TRANSACTION",
        ),
        gr.update(value=code_rows),
        gr.update(choices=codes, value=codes),
        gr.update(
            choices=list(REFERENCE_TYPE_CHOICES),
            value=global_reference.get("referenceType", "CONFIG_ITEM"),
        ),
        gr.update(
            value=global_reference.get("referenceName", ""),
            visible=not _is_deployment_reference(global_reference),
        ),
        gr.update(choices=list(CRYPTO_SCHEMES), value=crypto_scheme),
        gr.update(
            choices=list(REFERENCE_TYPE_CHOICES),
            value=enabled_reference.get("referenceType", "CONFIG_ITEM"),
        ),
        gr.update(
            value=enabled_reference.get("referenceName", ""),
            visible=not _is_deployment_reference(enabled_reference),
        ),
        gr.update(
            choices=list(GUIDED_CRYPTO_MODE_CHOICES),
            value=crypto_mode,
            interactive=crypto_scheme != "NONE",
        ),
        gr.update(
            choices=list(GUIDED_CIPHERTEXT_ENCODING_CHOICES),
            value=ciphertext_encoding,
            interactive=crypto_scheme != "NONE",
        ),
        gr.update(choices=list(REFERENCE_TYPE_CHOICES), value=key_reference_type),
        gr.update(
            value=peer_reference.get("referenceName", ""),
            visible=not _is_deployment_reference(peer_reference),
        ),
        gr.update(
            value=self_reference.get("referenceName", ""),
            visible=not _is_deployment_reference(self_reference),
        ),
        gr.update(
            value=static_reference.get("referenceName", ""),
            visible=not _is_deployment_reference(static_reference),
        ),
        gr.update(choices=list(SESSION_KEY_LENGTH_CHOICES), value=session_key_length),
        gr.update(choices=codes, value=codes),
        gr.update(value=communication_entry_type),
        gr.update(
            choices=list(MESSAGE_FORMATS), value=communication.get("messageFormat")
        ),
        gr.update(
            choices=list(CHARACTER_ENCODINGS),
            value=communication.get("characterEncoding"),
        ),
        gr.update(
            choices=(
                ["TRANSACTION_CODE"]
                if communication_entry_type == "SOCKET"
                else ["METHOD_LEVEL", "DIRECT_MANAGER"]
                if communication_entry_type == "HTTP"
                else list(ROUTING_STRATEGIES)
            ),
            value=(
                "TRANSACTION_CODE"
                if communication_entry_type == "SOCKET"
                else communication.get("routingStrategy")
            ),
            interactive=communication_entry_type != "SOCKET",
        ),
        gr.update(value=http.get("endpointPath", "")),
        gr.update(choices=list(HTTP_CONTENT_TYPES), value=http.get("contentType")),
        gr.update(choices=list(SOCKET_FRAMINGS), value=socket_framing),
        gr.update(value=socket.get("transactionCodeField", "")),
        gr.update(value=socket.get("lengthHeaderBytes")),
        gr.update(value=socket.get("delimiter", "")),
        gr.update(value=socket.get("fixedLengthBytes")),
        *_refresh_confirmation_panels(partial_ir, pending),
        gr.update(visible=crypto_scheme == "ENVELOPE_SM2_SM4"),
        gr.update(visible=crypto_scheme == "STATIC_SM4_ECB"),
        gr.update(visible=communication_entry_type == "HTTP"),
        gr.update(visible=communication_entry_type == "SOCKET"),
        gr.update(
            visible=(
                communication_entry_type == "SOCKET"
                and socket_framing == "LENGTH_PREFIXED"
            )
        ),
        gr.update(
            visible=(
                communication_entry_type == "SOCKET"
                and socket_framing == "DELIMITER_TERMINATED"
            )
        ),
        gr.update(
            visible=(
                communication_entry_type == "SOCKET"
                and socket_framing == "FIXED_LENGTH"
            )
        ),
        gr.update(value=crypto_fully_deferred),
    )


def _crypto_scheme_updates(
    scheme_id: str,
    _use_deployment_placeholders: bool = False,
    custom_text: str = "",
) -> tuple[Any, ...]:
    if str(custom_text or "").strip():
        return (
            gr.update(
                choices=list(GUIDED_CRYPTO_MODE_CHOICES),
                value=None,
                interactive=True,
            ),
            gr.update(
                choices=list(GUIDED_CIPHERTEXT_ENCODING_CHOICES),
                value=None,
                interactive=True,
            ),
            gr.update(visible=True),
            gr.update(visible=True),
        )
    if scheme_id == "NONE":
        return (
            gr.update(choices=["NONE"], value="NONE", interactive=False),
            gr.update(choices=["NONE"], value="NONE", interactive=False),
            gr.update(visible=False),
            gr.update(visible=False),
        )
    if scheme_id == "STATIC_SM4_ECB":
        return (
            gr.update(choices=["ECB"], value="ECB", interactive=False),
            gr.update(
                choices=list(GUIDED_CIPHERTEXT_ENCODING_CHOICES),
                value=None,
                interactive=True,
            ),
            gr.update(visible=False),
            gr.update(visible=True),
        )
    return (
        gr.update(
            choices=list(GUIDED_CRYPTO_MODE_CHOICES),
            value=None,
            interactive=True,
        ),
        gr.update(
            choices=list(GUIDED_CIPHERTEXT_ENCODING_CHOICES),
            value=None,
            interactive=True,
        ),
        gr.update(visible=scheme_id == "ENVELOPE_SM2_SM4"),
        gr.update(visible=False),
    )


def _crypto_deployment_updates(
    _use_deployment_placeholders: bool,
    scheme_id: str,
    global_reference_type: str,
    enabled_reference_type: str,
    key_reference_type: str,
) -> tuple[Any, ...]:
    return (
        gr.update(interactive=True),
        gr.update(visible=global_reference_type != DEPLOYMENT_REFERENCE_TYPE),
        gr.update(interactive=True),
        gr.update(visible=enabled_reference_type != DEPLOYMENT_REFERENCE_TYPE),
        gr.update(interactive=scheme_id == "ENVELOPE_SM2_SM4"),
        gr.update(interactive=scheme_id != "NONE"),
        gr.update(interactive=True),
        gr.update(visible=key_reference_type != DEPLOYMENT_REFERENCE_TYPE),
        gr.update(visible=key_reference_type != DEPLOYMENT_REFERENCE_TYPE),
        gr.update(visible=key_reference_type != DEPLOYMENT_REFERENCE_TYPE),
        gr.update(interactive=scheme_id == "ENVELOPE_SM2_SM4"),
    )


def _reference_name_update(reference_type: str) -> Any:
    return gr.update(visible=reference_type != DEPLOYMENT_REFERENCE_TYPE)


def _key_reference_name_updates(reference_type: str) -> tuple[Any, Any, Any]:
    visible = reference_type != DEPLOYMENT_REFERENCE_TYPE
    return (
        gr.update(visible=visible),
        gr.update(visible=visible),
        gr.update(visible=visible),
    )


def _communication_entry_updates(
    entry_type: str, custom_text: str = ""
) -> tuple[Any, ...]:
    if str(custom_text or "").strip():
        return (
            gr.update(choices=list(ROUTING_STRATEGIES), value=None, interactive=True),
            gr.update(visible=True),
            gr.update(visible=True),
        )
    if entry_type == "HTTP":
        return (
            gr.update(
                choices=["METHOD_LEVEL", "DIRECT_MANAGER"],
                value=None,
                interactive=True,
            ),
            gr.update(visible=True),
            gr.update(visible=False),
        )
    if entry_type == "SOCKET":
        return (
            gr.update(
                choices=["TRANSACTION_CODE"],
                value="TRANSACTION_CODE",
                interactive=False,
            ),
            gr.update(visible=False),
            gr.update(visible=True),
        )
    return (
        gr.update(choices=list(ROUTING_STRATEGIES), value=None, interactive=True),
        gr.update(visible=False),
        gr.update(visible=False),
    )


def _socket_framing_updates(
    framing: str, custom_text: str = ""
) -> tuple[Any, ...]:
    if str(custom_text or "").strip():
        return (
            gr.update(visible=True),
            gr.update(visible=True),
            gr.update(visible=True),
        )
    return (
        gr.update(visible=framing == "LENGTH_PREFIXED"),
        gr.update(visible=framing == "DELIMITER_TERMINATED"),
        gr.update(visible=framing == "FIXED_LENGTH"),
    )


def _code_scope_update(scope: str, custom_text: str = "") -> Any:
    return gr.update(
        visible=scope == "TRANSACTION" or bool(str(custom_text or "").strip())
    )


def _field_target_type_update(target_type: str, custom_text: str = "") -> Any:
    return gr.update(
        visible=target_type == "ARRAY" or bool(str(custom_text or "").strip())
    )


def _export_ir_confirmation(
    transactions_text: str,
    field_tables_text: str,
    code_tables_text: str,
    cryptography_text: str,
    communications_text: str,
    pending: list[dict[str, Any]],
) -> tuple[str, str, str]:
    try:
        if pending:
            raise gr.Error(f"仍有 {len(pending)} 个待人工确认项，请逐项修正后再导出")
        partial_ir = parse_group_texts(
            dict(
                zip(
                    PREDECISION_GROUPS,
                    (
                        transactions_text,
                        field_tables_text,
                        code_tables_text,
                        cryptography_text,
                        communications_text,
                    ),
                )
            )
        )
        output_path = export_confirmed_ir(
            partial_ir, PROJECT_ROOT / "generated" / "confirmed-ir.json"
        )
        rendered = output_path.read_text(encoding="utf-8")
        return (
            "**前五组 IR 校验通过，已可交给节点③决策。**",
            rendered,
            str(output_path),
        )
    except gr.Error:
        raise
    except Exception as error:
        raise gr.Error(str(error)) from error


def _store_workflow_session(session: WorkflowSession) -> str:
    session_id = uuid4().hex
    with _SESSION_LOCK:
        _WORKFLOW_SESSIONS[session_id] = session
    return session_id


def _get_workflow_session(session_id: str) -> WorkflowSession:
    with _SESSION_LOCK:
        session = _WORKFLOW_SESSIONS.get(session_id)
    if session is None:
        raise ValueError("网页工作流会话已失效，请重新上传接口文档")
    return session


def _discard_workflow_session(session_id: str) -> None:
    with _SESSION_LOCK:
        _WORKFLOW_SESSIONS.pop(session_id, None)


def _workflow_progress_bar(state: str = "idle") -> str:
    active_by_state = {
        "extracting": 1,
        "extraction_error": 1,
        "confirmation": 2,
        "confirmation_error": 2,
        "decision": 3,
        "decision_error": 3,
        "generation": 4,
        "generation_error": 4,
        "validation": 5,
        "validation_error": 5,
    }
    active = active_by_state.get(state)
    error = state.endswith("_error")
    rendered_steps: list[str] = []
    for index, (name, description) in enumerate(WORKFLOW_STEPS, start=1):
        classes = ["workflow-step"]
        if state == "complete" or (active is not None and index < active):
            classes.append("is-complete")
        if index == active:
            classes.append("is-error" if error else "is-active")
        current = ' aria-current="step"' if index == active else ""
        rendered_steps.append(
            f'<div class="{" ".join(classes)}"{current}>'
            f'<span class="workflow-index">{index}</span>'
            f'<span><strong>{name}</strong><small>{description}</small></span>'
            "</div>"
        )
    return (
        '<div class="workflow-strip" role="list" '
        'aria-label="AI 接口适配五节点流程">'
        + "".join(rendered_steps)
        + "</div>"
    )


def _workflow_stage(update: dict[str, Any]) -> str:
    node = next(iter(update), "")
    payload = update.get(node) or {}
    if node == "confirm":
        return "decision"
    if node == "decide":
        return "generation"
    if node == "generate":
        return "validation"
    if node == "validate":
        return "validation" if payload.get("validationPassed") else "generation"
    if node == "failure":
        return "validation_error"
    return "complete"


def _run_unified_extraction(
    document_file: str | None,
    task_mode: str = DEFAULT_TASK_MODE,
    integration_context_id: str = "",
    progress: gr.Progress | None = None,
):
    progress = progress or gr.Progress()
    empty_groups = ("", "", "", "", "")
    empty_evidence = ("", "", "", "", "")
    hidden = gr.update(visible=False)
    progress(0, desc="节点①：正在读取并解析接口文档")
    reset = (
        "",
        "**正在执行节点①：感知提取。** 正在解析文档并调用模型，通常需要数分钟；请保持本页开启。",
        *empty_groups,
        [],
        gr.update(choices=[], value=None),
        "",
        [],
        hidden,
        hidden,
        gr.update(interactive=False),
        {},
        _workflow_progress_bar("extracting"),
        [],
        *empty_evidence,
    )
    yield reset
    if not document_file:
        yield (
            "",
            "**提取失败：请上传接口文档。**",
            *empty_groups,
            [],
            gr.update(choices=[], value=None),
            "",
            [],
            hidden,
            hidden,
            gr.update(interactive=False),
            {},
            _workflow_progress_bar("extraction_error"),
            [],
            *empty_evidence,
        )
        return
    try:
        load_project_env()
        run_dir = PROJECT_ROOT / "generated" / "web-runs" / uuid4().hex
        services = _tracked_extraction_services(progress)
        if task_mode == EXTEND_TASK_MODE:
            services = build_extension_workflow_services(
                integration_context_id,
                services,
            )
        elif task_mode != DEFAULT_TASK_MODE:
            raise ValueError(f"未知任务模式：{task_mode}")
        document_path = convert_doc_to_docx(Path(document_file))
        session = start_agent_workflow_session(
            document_path,
            run_dir,
            max_extraction_attempts=3,
            max_generation_attempts=3,
            services=services,
        )
        partial_ir, pending = load_confirmation_artifact(
            {
                "partialIr": session.interrupt_payload["partialIr"],
                "pendingConfirmations": session.interrupt_payload[
                    "pendingConfirmations"
                ],
            }
        )
        pending = reconcile_pending_confirmations(partial_ir, pending)
        consistency_findings = session.interrupt_payload.get(
            "consistencyFindings", []
        )
        unusable = _unusable_core_structure(partial_ir)
        choices = pending_choices(pending)
        selected = choices[0][1] if choices else None
        confirmation_evidence = build_confirmation_evidence(
            document_path, partial_ir=partial_ir, pending=pending
        )
        rendered_evidence = tuple(
            render_confirmation_evidence_group(group, confirmation_evidence)
            for group in (
                "transactions",
                "fieldTables",
                "codeTables",
                "cryptography",
                "communications",
            )
        )
        session_id = "" if unusable else _store_workflow_session(session)
        progress(1, desc="节点①：提取与校验完成")
        yield (
            session_id,
            _extraction_status(partial_ir, pending),
            *_group_outputs(partial_ir),
            pending_rows(pending),
            gr.update(choices=choices, value=selected),
            _confirmation_summary(partial_ir, pending),
            pending,
            gr.update(visible=True),
            hidden,
            gr.update(interactive=not unusable and not pending),
            partial_ir,
            _workflow_progress_bar("extraction_error" if unusable else "confirmation"),
            _consistency_finding_rows(consistency_findings),
            *rendered_evidence,
        )
    except Exception as error:  # noqa: BLE001 - surface provider and extraction errors
        LOGGER.exception("Gradio 节点①提取失败")
        yield (
            "",
            f"**节点①失败：** {error}",
            *empty_groups,
            [],
            gr.update(choices=[], value=None),
            "",
            [],
            hidden,
            hidden,
            gr.update(interactive=False),
            {},
            _workflow_progress_bar("extraction_error"),
            [],
            *empty_evidence,
        )


def _render_current_field_evidence(
    document_file: str | None,
    partial_ir: dict[str, Any],
    transaction_code: str | None,
    direction: str | None,
    field_name: str | None,
) -> str:
    if not document_file:
        return ""
    evidence = build_confirmation_evidence(
        Path(document_file),
        partial_ir=partial_ir or {},
        context=ConfirmationEvidenceContext(
            transaction_code=transaction_code,
            direction=direction,
            field_name=field_name,
        ),
    )
    return render_confirmation_evidence_group("fieldTables", evidence)


def _render_current_code_evidence(
    document_file: str | None,
    partial_ir: dict[str, Any],
    code_set_id: str | None,
) -> str:
    if not document_file:
        return ""
    evidence = build_confirmation_evidence(
        Path(document_file),
        partial_ir=partial_ir or {},
        context=ConfirmationEvidenceContext(code_set_id=code_set_id),
    )
    return render_confirmation_evidence_group("codeTables", evidence)


def _communication_routing_guidance(
    document_file: str | None,
    partial_ir: dict[str, Any],
    selected_entry_type: str | None = None,
) -> str:
    """Render an evidence-grounded routing recommendation without hiding uncertainty."""

    communications = [
        item
        for item in (partial_ir or {}).get("communications", [])
        if isinstance(item, dict)
    ]
    entry_types = {
        str(item.get("entryType", "")).strip()
        for item in communications
        if item.get("entryType")
    }
    entry_type = str(selected_entry_type or "").strip()
    if not entry_type and len(entry_types) == 1:
        entry_type = next(iter(entry_types))

    strategies = {
        str(item.get("routingStrategy", "")).strip()
        for item in communications
        if item.get("routingStrategy")
    }
    extracted_strategy = next(iter(strategies)) if len(strategies) == 1 else ""
    evidence_block = None
    if document_file:
        try:
            evidence_block = build_confirmation_evidence(
                Path(document_file), partial_ir=partial_ir or {}
            )["communications"]["routingStrategy"]
        except (KeyError, OSError, ValueError):
            evidence_block = None

    excerpt = evidence_block.excerpts[0] if evidence_block and evidence_block.found else None
    quote = excerpt.quote if excerpt else ""
    quote_html = html.escape(quote, quote=False).replace("\n", " ")
    location_html = html.escape(excerpt.location, quote=True) if excerpt else ""
    mentions_transaction_code = bool(
        re.search(r"交易(?:代码|码)|JYDM", quote, flags=re.IGNORECASE)
    )

    if entry_type == "SOCKET":
        if excerpt and mentions_transaction_code:
            return (
                "**根据文档要求，AI 建议选择 `TRANSACTION_CODE`。** "
                "文档明确要求从 Socket 报文中的交易码分发，因此不能改成 HTTP 的方法级路由。"
                f"<br><small>依据：{location_html}：{quote_html}</small>"
            )
        return (
            "**AI 与规则建议选择 `TRANSACTION_CODE`。** 当前入口为 Socket，同一连接上的报文"
            "必须先读取交易码才能找到对应处理器；文档中未找到可逐字引用的路由要求，请人工复核。"
        )

    if extracted_strategy in {"METHOD_LEVEL", "DIRECT_MANAGER"}:
        if excerpt:
            return (
                f"**AI 建议选择 `{extracted_strategy}`。** 节点①已按文档线索提取出该策略。"
                f"<br><small>依据：{location_html}：{quote_html}</small>"
            )
        return (
            f"**AI 初步建议选择 `{extracted_strategy}`，但建议人工复核。** "
            "节点①给出了该结构化结果，文档中未找到可逐字展示的路由原文。"
        )

    if excerpt:
        return (
            "**AI 暂未形成唯一的路由建议。** 文档出现了路由线索，但不足以在 "
            "`METHOD_LEVEL` 与 `DIRECT_MANAGER` 之间唯一确定。"
            f"<br><small>依据：{location_html}：{quote_html}</small>"
        )
    return (
        "**AI 暂未形成唯一的路由建议。** 文档中未找到明确的路由描述，请根据接口数量"
        "和分发逻辑放置位置进行选择。"
    )


def _uniform_nonempty(values: list[Any]) -> Any:
    cleaned = [value for value in values if value not in (None, "")]
    if not cleaned or len(cleaned) != len(values):
        return None
    first = cleaned[0]
    return first if all(value == first for value in cleaned[1:]) else None


def _document_confirmed_field_updates(
    label: str,
    extracted_value: Any,
    evidence_block: Any,
    value_patterns: dict[str, tuple[str, ...]],
) -> tuple[Any, Any, Any]:
    match = unique_explicit_evidence_value(evidence_block, value_patterns)
    if match is None or extracted_value != match[0]:
        return (
            gr.update(value="", visible=False),
            gr.update(visible=True),
            gr.update(interactive=True),
        )
    value, excerpt = match
    location = html.escape(excerpt.location, quote=True)
    quote = html.escape(excerpt.quote, quote=False).replace("\n", " ")
    status = (
        f"**已从文档确认，无需选择：{label} = {value}**\n\n"
        f"<p><strong>文档依据：</strong><code>{location}</code></p>"
        f"<blockquote>{quote}</blockquote>"
    )
    return (
        gr.update(value=status, visible=True),
        gr.update(visible=False),
        gr.update(value=value, interactive=False),
    )


def _document_confirmed_decision_updates(
    document_file: str | None,
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
) -> tuple[Any, ...]:
    """Hide choice controls only for values proven by one explicit source value."""

    _ = pending
    default = (
        gr.update(value="", visible=False),
        gr.update(visible=True),
        gr.update(interactive=True),
    )
    if not document_file:
        return (*default, *default, *default, *default)

    partial_ir = partial_ir or {}
    evidence = build_confirmation_evidence(
        Path(document_file), partial_ir=partial_ir, pending=pending or []
    )
    transactions = [
        item
        for item in partial_ir.get("transactions", [])
        if isinstance(item, dict)
    ]
    policies = [
        item
        for item in partial_ir.get("cryptography", {}).get("policies", [])
        if isinstance(item, dict)
    ]
    communications = [
        item
        for item in partial_ir.get("communications", [])
        if isinstance(item, dict)
    ]
    entry_patterns = {
        "HTTP": (r"(?<![A-Za-z0-9_])HTTPS?(?![A-Za-z0-9_])",),
        "SOCKET": (
            r"(?<![A-Za-z0-9_])SOCKET(?![A-Za-z0-9_])",
            r"(?<![A-Za-z0-9_])TCP(?![A-Za-z0-9_])",
        ),
    }
    return (
        *_document_confirmed_field_updates(
            "入口类型",
            _uniform_nonempty([item.get("entryType") for item in transactions]),
            evidence["transactions"]["entryType"],
            entry_patterns,
        ),
        *_document_confirmed_field_updates(
            "分组模式",
            _uniform_nonempty(
                [item.get("algorithms", {}).get("mode") for item in policies]
            ),
            evidence["cryptography"]["mode"],
            {"ECB": (r"ECB",), "CBC": (r"CBC",), "GCM": (r"GCM",)},
        ),
        *_document_confirmed_field_updates(
            "入口类型",
            _uniform_nonempty([item.get("entryType") for item in communications]),
            evidence["communications"]["entryType"],
            entry_patterns,
        ),
        *_document_confirmed_field_updates(
            "报文格式",
            _uniform_nonempty([item.get("messageFormat") for item in communications]),
            evidence["communications"]["messageFormat"],
            {"JSON": (r"JSON",), "XML": (r"XML",)},
        ),
    )


def _workflow_progress(update: dict[str, Any]) -> str:
    node = next(iter(update), "")
    payload = update.get(node) or {}
    if node == "confirm":
        return (
            "**节点②确认结果已写回。** "
            "节点③正在根据 IR 确定工程结构与适配点。"
        )
    if node == "decide":
        return (
            "**节点③决策已完成。** "
            "节点④正在按固定 api/db/impl 模板生成 Java 工程。"
        )
    if node == "generate":
        attempt = payload.get("generationAttempts", 1)
        return (
            f"**节点④第 {attempt} 次生成已完成。** "
            "节点⑤正在运行 javac 零警告编译与 IR 落地检查。"
        )
    if node == "validate":
        if payload.get("validationPassed"):
            return "**节点⑤验证通过。** 正在汇总生成文件和验证报告。"
        attempt = payload.get("generationAttempts", 1)
        return (
            f"**节点⑤第 {attempt} 次验证未通过。** "
            "节点④正在根据验证反馈进行有界重新生成。"
        )
    if node == "failure":
        return "**节点⑤已停止：验证在重试上限内未通过。**"
    return "**五节点工作流已完成。**"


def _generated_file_rows(project_path: Path) -> list[list[str]]:
    rows: list[list[str]] = []
    for path in sorted(item for item in project_path.rglob("*") if item.is_file()):
        relative = path.relative_to(project_path).as_posix()
        if path.suffix == ".java":
            kind = "Java 源码"
        elif path.name == "pom.xml":
            kind = "Maven 配置"
        elif path.name == "generation-manifest.json":
            kind = "生成清单"
        elif path.name == "README.md":
            kind = "项目说明"
        else:
            kind = "工程文件"
        rows.append([kind, relative])
    return rows


def _key_generated_file_rows(rows: list[list[str]]) -> list[list[str]]:
    key_paths = {
        "README.md",
        "generation-manifest.json",
        "change-manifest.json",
        "pom.xml",
    }
    return [row for row in rows if len(row) >= 2 and row[1] in key_paths]


def _generated_file_summary(rows: list[list[str]]) -> str:
    java_count = sum(1 for kind, _path in rows if kind == "Java 源码")
    return (
        f"**工程已生成，共 {len(rows)} 个文件。** "
        f"其中 Java 源码 {java_count} 个；下方仅展示项目说明、"
        "根 Maven 配置和生成清单，完整路径可点击展开。"
    )


def _validation_rows(report: dict[str, Any]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    status_labels = {
        "passed": "通过",
        "failed": "失败",
        "warning": "提示",
        "skipped": "跳过",
    }
    for check in report.get("checks", []):
        check_id = str(check.get("id", ""))
        issues = check.get("issues", [])
        summary = "；".join(str(issue.get("message", "")) for issue in issues[:2])
        status = str(
            check.get("status") or ("passed" if check.get("passed") else "failed")
        )
        rows.append(
            [
                _validation_title(check),
                _validation_explanation(check_id, check.get("details", {})),
                status_labels.get(status, "失败"),
                len(issues),
                summary,
            ]
        )
    return rows


_VALIDATION_TITLES = {
    "compile": "编译验证",
    "business_stubs": "业务留桩",
    "key_literals": "密钥字面量扫描",
    "ir_landing": "IR 落地一致性",
    "blueprint_contract": "生成蓝图契约",
    "change_integrity": "工程改动完整性",
    "blueprint_artifacts": "蓝图产物一致性",
    "runtime_wiring": "运行态接入提示",
}

_VALIDATION_EXPLANATIONS = {
    "business_stubs": (
        "所有需人工填写的业务实现位置都保留 TODO 占位，"
        "工具没有擅自猜测或补写业务逻辑。"
    ),
    "key_literals": "生成代码中未出现任何硬编码的密钥、证书或 token 明文。",
    "ir_landing": (
        "已确认的交易、字段、码值数量与实际生成产物逐项对齐，"
        "确认没有遗漏或多生成内容。"
    ),
    "blueprint_contract": (
        "生成蓝图引用的 IR、骨架模板和目标工程都真实存在，"
        "且版本、哈希与结构符合契约。"
    ),
    "change_integrity": (
        "只允许修改工程副本中蓝图授权的文件，"
        "原工程内容和受保护目录未被意外改写。"
    ),
    "blueprint_artifacts": (
        "新增类的模块、包名、类名、继承/接口、注解与 DTO 字段"
        "都与人工确认的生成蓝图一致。"
    ),
    "runtime_wiring": (
        "入口类既没有 HTTP 路由注解，也没有被现有装配代码引用，"
        "说明生成后还需要人工注册；该提示不影响编译与产物一致性结论。"
    ),
}


def _validation_title(check: dict[str, Any]) -> str:
    check_id = str(check.get("id", ""))
    raw_name = str(check.get("name", "") or "")
    if check_id in _VALIDATION_TITLES:
        return _VALIDATION_TITLES[check_id]
    return raw_name or check_id or "系统扩展验证项"


def _validation_explanation(check_id: str, details: Any) -> str:
    if check_id == "compile":
        detail_map = details if isinstance(details, dict) else {}
        tool = str(detail_map.get("tool", "")).lower()
        options = [str(item) for item in detail_map.get("options", [])]
        command = [str(item) for item in detail_map.get("command", [])]
        if tool == "mvn":
            return (
                "新增代码已通过现有工程自身的 Maven 构建与测试，"
                "确认它能与原工程一起正常构建。"
            )
        if tool == "javac" and "--release" in command:
            return (
                "当前环境无 Maven，已回退用 javac 按 Java 8 标准编译"
                "现有工程源码，确认新增骨架的结构和类型引用合法。"
            )
        if "--release" in options and "8" in options:
            return (
                "生成的 Java 源码在 Java 8 下以零警告标准编译，"
                "确认骨架结构和类型引用合法可用。"
            )
        return "生成的 Java 源码已通过当前工程的编译门禁，确认结构和类型引用合法。"
    return _VALIDATION_EXPLANATIONS.get(
        check_id,
        "这是系统扩展的验证项；具体核查结果以失败摘要和下载的完整验证报告为准。",
    )


_JAVAC_DIAGNOSTIC = re.compile(
    r"^(?P<file>.+\.java):(?P<line>\d+):\s*"
    r"(?:error|错误|warning|警告):\s*(?P<message>.+)$",
    re.IGNORECASE,
)


def _validation_diagnostic_rows(
    report: dict[str, Any], project_path: Path | None = None
) -> list[list[Any]]:
    rows: list[list[Any]] = []
    seen: set[tuple[str, int, str]] = set()
    project_root = project_path.resolve() if project_path else None
    for check in report.get("checks", []):
        check_name = check.get("name", check.get("id", ""))
        diagnostics: list[Any] = list(
            check.get("details", {}).get("diagnostics", [])
        )
        if not diagnostics:
            for issue in check.get("issues", []):
                diagnostics.extend(issue.get("diagnostics", []))
        current: dict[str, Any] | None = None
        added_for_check = False

        def append_current(name: str = check_name) -> None:
            nonlocal current, added_for_check
            if current is None:
                return
            message = "\n".join(current["messages"])
            key = (current["source"], current["line"], message)
            if key not in seen:
                seen.add(key)
                rows.append(
                    [
                        name,
                        current["source"],
                        current["line"],
                        message,
                    ]
                )
                added_for_check = True
            current = None

        for diagnostic in diagnostics:
            rendered = str(diagnostic).strip()
            match = _JAVAC_DIAGNOSTIC.match(rendered)
            if not match:
                if current and rendered and not re.fullmatch(
                    r"\d+\s*(?:个)?(?:错误|警告|errors?|warnings?)",
                    rendered,
                    re.IGNORECASE,
                ):
                    current["messages"].append(rendered)
                continue
            append_current()
            source = Path(match.group("file"))
            rendered_source = str(source)
            if project_root:
                try:
                    resolved_source = (
                        source.resolve()
                        if source.is_absolute()
                        else (project_root / source).resolve()
                    )
                    rendered_source = resolved_source.relative_to(
                        project_root
                    ).as_posix()
                except ValueError:
                    rendered_source = str(source)
            line = int(match.group("line"))
            current = {
                "source": rendered_source,
                "line": line,
                "messages": [match.group("message").strip()],
            }
        append_current()

        is_compile_check = check.get("id") == "compile" or "Java 编译" in str(
            check.get("name", "")
        )
        if not check.get("passed") and is_compile_check and not added_for_check:
            fallback: list[str] = []
            for issue in check.get("issues", []):
                message = str(issue.get("message", "")).strip()
                if message and message not in fallback:
                    fallback.append(message)
            for diagnostic in diagnostics:
                rendered = str(diagnostic).strip()
                if rendered and rendered not in fallback:
                    fallback.append(rendered)
            if not fallback:
                fallback.append("javac 编译或零警告门禁失败，未返回文件位置")
            rows.append(
                [
                    check_name,
                    "",
                    None,
                    "\n".join(fallback),
                ]
            )
    return rows


def _collapsed_result_details() -> tuple[Any, ...]:
    return (
        "",
        [],
        gr.update(visible=False, open=False),
        gr.update(open=False),
    )


def _continue_unified_workflow(
    session_id: str,
    partial_ir: dict[str, Any],
    pending: list[dict[str, Any]],
):
    hidden = gr.update(visible=False)
    current_stage = "confirmation"
    pending = reconcile_pending_confirmations(partial_ir or {}, pending or [])
    if pending:
        pending_status = _extraction_status(partial_ir or {}, pending)
        yield (
            pending_status,
            hidden,
            [],
            "",
            [],
            "",
            None,
            None,
            None,
            [],
            _workflow_progress_bar("confirmation"),
            *_collapsed_result_details(),
        )
        return
    try:
        session = _get_workflow_session(session_id)
        current = workflow_session_state(session)
        if current.get("status") != "waiting_confirmation":
            raise ValueError("当前工作流不再等待人工确认")
        confirmed = validate_confirmed_ir(partial_ir)
        yield (
            "**正在校验节点②人工确认结果…**",
            hidden,
            [],
            "",
            [],
            "",
            None,
            None,
            None,
            [],
            _workflow_progress_bar("confirmation"),
            *_collapsed_result_details(),
        )
        for update in stream_agent_workflow_session(session, confirmed):
            current_stage = _workflow_stage(update)
            yield (
                _workflow_progress(update),
                hidden,
                [],
                "",
                [],
                "",
                None,
                None,
                None,
                [],
                _workflow_progress_bar(current_stage),
                *_collapsed_result_details(),
            )

        final = workflow_session_state(session)
        _discard_workflow_session(session_id)
        report = final.get("validationReport", {})
        summary = report.get("summary", {})
        project_path = Path(final["generatedProjectPath"])
        archive_path = Path(
            shutil.make_archive(
                str(session.run_dir / "java-project"),
                "zip",
                root_dir=project_path,
            )
        )
        passed = bool(final.get("validationPassed"))
        generated_rows = _generated_file_rows(project_path)
        diagnostic_rows = _validation_diagnostic_rows(report, project_path)
        status = "通过" if passed else "未通过"
        warning_issues = int(summary.get("warningIssueCount", 0) or 0)
        warning_text = f"提示 {warning_issues} 个　" if warning_issues else ""
        validation_summary = (
            f"**验证{status}**　"
            f"{summary.get('passed', 0)}/{summary.get('total', 0)} 项通过　"
            f"问题 {int(summary.get('issueCount', 0) or 0) - warning_issues} 个　"
            f"{warning_text}"
            f"生成 {final.get('generationAttempts', 0)} 次"
        )
        final_status = (
            "**五节点工作流已完成，工程与验证报告已生成。**"
            if passed
            else "**工作流已结束，请查看未通过的验证项。**"
        )
        yield (
            final_status,
            gr.update(visible=True),
            generated_rows,
            validation_summary,
            _validation_rows(report),
            str(project_path),
            str(archive_path),
            str(session.run_dir / "workflow-report.json"),
            final.get("validationReportPath"),
            diagnostic_rows,
            _workflow_progress_bar("complete" if passed else "validation_error"),
            _generated_file_summary(generated_rows),
            _key_generated_file_rows(generated_rows),
            gr.update(visible=bool(diagnostic_rows), open=bool(diagnostic_rows)),
            gr.update(open=False),
        )
    except Exception as error:  # noqa: BLE001 - keep the browser as the sole error surface
        LOGGER.exception("Gradio 工作流执行失败")
        yield (
            f"**工作流失败：** {error}",
            hidden,
            [],
            "",
            [],
            "",
            None,
            None,
            None,
            [],
            _workflow_progress_bar(f"{current_stage}_error"),
            *_collapsed_result_details(),
        )


def build_app() -> gr.Blocks:
    with gr.Blocks(title="AI驱动接口智能适配系统", css=APP_CSS) as demo:
        gr.Markdown("# AI驱动接口智能适配系统", elem_id="app-title")

        with gr.Tab("接口智能适配 Agent"):
            unified_session = gr.State("")
            integration_context = gr.State("")
            integration_selected_row = gr.State(None)
            unified_pending_state = gr.State([])
            unified_ir_state = gr.State({})
            transaction_guidance_state = gr.State({})
            field_guidance_state = gr.State({})
            code_guidance_state = gr.State({})
            crypto_guidance_state = gr.State({})
            communication_guidance_state = gr.State({})
            task_mode = gr.Radio(
                choices=list(TASK_MODE_CHOICES),
                value=DEFAULT_TASK_MODE,
                label="本次任务",
            )
            with gr.Group(
                visible=False,
                elem_classes=["workspace-band"],
            ) as integration_panel:
                gr.Markdown(
                    "### 先理解已有工程，再按确认的骨架生成到副本"
                )
                integration_archive = gr.File(
                    label="上传已有 Java 工程 ZIP",
                    file_types=[".zip"],
                    type="filepath",
                    elem_classes=["compact-upload"],
                )
                with gr.Row():
                    integration_analyze_button = gr.Button(
                        "理解工程骨架",
                        variant="primary",
                        size="sm",
                        scale=0,
                        min_width=180,
                    )
                integration_status = gr.Markdown(
                    "**等待上传 Java 工程 ZIP。**"
                )
                with gr.Accordion(
                    "查看 AI 对现有骨架的解读",
                    open=False,
                    elem_classes=["fixed-scroll-accordion"],
                ):
                    integration_ai_reading = gr.Markdown()
                gr.Markdown(
                    "**位置表说明：** `LAYER_ANCHOR_*` 行用于核对七层已有模块与包，"
                    "不会生成 Java 文件；其余角色是本次将新增的实际产物。"
                )
                integration_placements = gr.Dataframe(
                    value=[],
                    headers=PLACEMENT_HEADERS,
                    datatype=["str"] * len(PLACEMENT_HEADERS),
                    type="array",
                    label="七层骨架与生成位置建议（可编辑模块和包名）",
                    elem_id="integration-placement-table",
                    interactive=False,
                    wrap=True,
                    height=520,
                    row_count=(1, "dynamic"),
                    col_count=(len(PLACEMENT_HEADERS), "fixed"),
                    column_widths=["24%", "18%", "27%", "31%"],
                )
                with gr.Row():
                    integration_delete_row_button = gr.Button(
                        "删除选中行",
                        variant="secondary",
                        size="sm",
                        scale=0,
                        min_width=150,
                    )
                    integration_table_status = gr.Markdown()
                with gr.Row():
                    integration_confirm_button = gr.Button(
                        "确认骨架与生成位置",
                        variant="primary",
                        interactive=False,
                        elem_classes=["primary-cta"],
                    )
                    integration_template_download = gr.File(
                        label="下载候选骨架模板",
                        interactive=False,
                    )
            unified_progress = gr.HTML(
                _workflow_progress_bar(), elem_id="workflow-progress"
            )
            integration_confirmed_anchor = gr.HTML(
                "",
                visible=False,
                elem_id="integration-confirmed-anchor",
                elem_classes=["workflow-scroll-target"],
            )
            unified_document = gr.File(
                label="上传接口文档",
                file_types=[".docx", ".doc", ".md", ".markdown", ".txt"]
                + ([".pdf"] if pdf_entry_enabled() else []),
                type="filepath",
                elem_id="unified-document-upload",
                elem_classes=["workflow-scroll-target", "compact-upload"],
            )
            unified_status = gr.Markdown("**等待上传接口文档。**")

            with gr.Group(
                visible=False,
                elem_classes=["workspace-band"],
            ) as unified_confirmation_panel:
                unified_confirmation_summary = gr.Markdown()
                with gr.Accordion(
                    "详细字段与码值列表",
                    open=False,
                    elem_id="extraction-details-accordion",
                    elem_classes=[
                        "fixed-scroll-accordion",
                        "extraction-details-scroll-accordion",
                    ],
                ):
                    unified_transaction_preview = gr.Dataframe(
                        value=[],
                        headers=TRANSACTION_PREVIEW_HEADERS,
                        datatype=["str"] * len(TRANSACTION_PREVIEW_HEADERS),
                        type="array",
                        label="提取的交易列表",
                        height=220,
                        interactive=False,
                        wrap=True,
                        column_widths=["20%", "55%", "25%"],
                        elem_classes=["fixed-preview-table", "preview-table-compact"],
                    )
                    unified_field_transaction_filter = gr.Dropdown(
                        choices=[("全部交易", ALL_PREVIEW_ITEMS)],
                        value=ALL_PREVIEW_ITEMS,
                        label="按交易筛选字段",
                    )
                    unified_field_preview = gr.Dataframe(
                        value=[],
                        headers=FIELD_PREVIEW_HEADERS,
                        datatype=["str"] * len(FIELD_PREVIEW_HEADERS),
                        type="array",
                        label="提取的字段列表",
                        height=420,
                        interactive=False,
                        wrap=True,
                        column_widths=[
                            "13%",
                            "8%",
                            "16%",
                            "13%",
                            "12%",
                            "9%",
                            "29%",
                        ],
                        elem_classes=["fixed-preview-table", "preview-table-standard"],
                    )
                    unified_code_dimension_filter = gr.Dropdown(
                        choices=[("全部维度", ALL_PREVIEW_ITEMS)],
                        value=ALL_PREVIEW_ITEMS,
                        label="按维度筛选码值",
                    )
                    unified_code_preview = gr.Dataframe(
                        value=[],
                        headers=CODE_PREVIEW_HEADERS,
                        datatype=["str"] * len(CODE_PREVIEW_HEADERS),
                        type="array",
                        label="提取的码值列表",
                        height=420,
                        interactive=False,
                        wrap=True,
                        column_widths=[
                            "18%",
                            "18%",
                            "10%",
                            "18%",
                            "12%",
                            "24%",
                        ],
                        elem_classes=["fixed-preview-table", "preview-table-standard"],
                    )
                with gr.Accordion(
                    "点击查看协议一致性核查详情",
                    open=False,
                    elem_classes=[
                        "fixed-scroll-accordion",
                        "single-table-scroll-accordion",
                    ],
                ):
                    unified_consistency_summary = gr.Markdown(
                        _consistency_review_summary([]),
                        elem_id="protocol-consistency-summary",
                    )
                    unified_consistency_table = gr.Dataframe(
                        value=[],
                        headers=CONSISTENCY_HEADERS,
                        datatype=["str"] * len(CONSISTENCY_HEADERS),
                        type="array",
                        label="协议一致性问题",
                        height=260,
                        interactive=False,
                        wrap=True,
                        column_widths=[
                            "8%",
                            "7%",
                            "11%",
                            "16%",
                            "13%",
                            "13%",
                            "16%",
                            "7%",
                            "9%",
                        ],
                    )
                with gr.Accordion(
                    "查看原始 IR（JSON）",
                    open=False,
                    elem_classes=["fixed-scroll-accordion"],
                ), gr.Tabs():
                    with gr.Tab("交易清单"):
                        unified_transactions = gr.Code(
                            label="transactions",
                            language="json",
                            lines=18,
                            interactive=False,
                        )
                    with gr.Tab("字段表"):
                        unified_fields = gr.Code(
                            label="fieldTables",
                            language="json",
                            lines=24,
                            interactive=False,
                        )
                    with gr.Tab("码值表"):
                        unified_codes = gr.Code(
                            label="codeTables",
                            language="json",
                            lines=22,
                            interactive=False,
                        )
                    with gr.Tab("加解密"):
                        unified_crypto = gr.Code(
                            label="cryptography",
                            language="json",
                            lines=22,
                            interactive=False,
                        )
                    with gr.Tab("通讯/入口"):
                        unified_communications = gr.Code(
                            label="communications",
                            language="json",
                            lines=22,
                            interactive=False,
                        )
                with gr.Accordion(
                    "点击查看待人工确认清单",
                    open=False,
                    elem_classes=[
                        "fixed-scroll-accordion",
                        "single-table-scroll-accordion",
                    ],
                ):
                    unified_pending_table = gr.Dataframe(
                        headers=PENDING_HEADERS,
                        datatype=[
                            "number",
                            "str",
                            "str",
                            "str",
                            "str",
                            "number",
                        ],
                        label="待人工确认清单",
                        height=260,
                        interactive=False,
                        wrap=True,
                    )
                unified_pending_item = gr.Dropdown(choices=[], visible=False)
                unified_cross_status = gr.Markdown(visible=False)

                with gr.Group(
                    visible=False,
                    elem_id="transaction-confirmation-group",
                    elem_classes=[
                        "workflow-scroll-target",
                        "confirmation-workbench",
                    ],
                ) as transaction_confirmation_group:
                    with gr.Group(
                        elem_id="transaction-guidance-questions",
                        elem_classes=["workflow-scroll-target"],
                    ) as transaction_guidance_questions:
                        gr.Markdown(
                            "#### 关键决策：外部请求通过哪种通道进入系统？\n"
                            "这会决定生成 HTTP 控制器还是长连接 Socket 接收器，也必须和后面的通讯配置保持一致。"
                            "节点①识别出了交易，但文档没有明确唯一入口，因此需要你确认。"
                        )
                        with gr.Accordion(
                            "查看AI找到的文档依据",
                            open=False,
                            elem_classes=["fixed-scroll-accordion"],
                        ):
                            transaction_confirmation_evidence = gr.Markdown(
                                elem_id="confirmation-evidence-transactions"
                            )
                        transaction_targets = gr.CheckboxGroup(
                            choices=[],
                            label="这些交易采用同一种入口",
                            info="这里只决定本次答案应用到哪些交易，不会改变交易码或交易名称。",
                        )
                        transaction_entry_confirmed = gr.Markdown(visible=False)
                        with gr.Group() as transaction_entry_question:
                            transaction_entry_type = gr.Radio(
                                choices=[
                                    ("HTTP - 生成按 URL 接收请求的接口，适合常见 JSON/XML 调用", "HTTP"),
                                    ("SOCKET - 生成持续监听端口的入口，需要额外确认分帧和交易码位置", "SOCKET"),
                                ],
                                label="入口类型",
                            )
                            transaction_entry_type_custom = gr.Textbox(
                                label="或直接描述你的判断",
                                placeholder="Type something...",
                                info="例如“对方通过普通 HTTP POST 调用”。AI 会先转换为允许的入口类型并展示预览。",
                                interactive=True,
                                elem_id="transaction-entry-custom",
                            )
                        transaction_preview = gr.Button("生成确认预览", variant="primary")
                    with gr.Group(
                        visible=False,
                        elem_id="transaction-guidance-review",
                        elem_classes=["workflow-scroll-target"],
                    ) as transaction_guidance_review:
                        transaction_guidance_summary = gr.Markdown()
                        with gr.Row():
                            transaction_guidance_edit = gr.Button("返回修改")
                            transaction_guidance_confirm = gr.Button(
                                "确认并写入 IR", variant="primary"
                            )
                with gr.Group(
                    visible=False,
                    elem_id="field-confirmation-group",
                    elem_classes=[
                        "workflow-scroll-target",
                        "confirmation-workbench",
                    ],
                ) as field_confirmation_group:
                    with gr.Group(
                        elem_id="field-guidance-questions",
                        elem_classes=["workflow-scroll-target"],
                    ) as field_guidance_questions:
                        gr.Markdown(
                            "#### 文档中的这一项应该怎样变成程序字段？\n"
                            "字段名称和文档原始类型会原样保留；目标类型、是否必填和长度约束会影响 DTO 类型、"
                            "输入校验以及后续 JSON/XML 转换。节点①没有形成可通过 Schema 的完整字段时才会显示这里。"
                        )
                        with gr.Accordion(
                            "查看AI找到的文档依据",
                            open=False,
                            elem_classes=["fixed-scroll-accordion"],
                        ):
                            field_confirmation_evidence = gr.Markdown(
                                elem_id="confirmation-evidence-field-tables"
                            )
                        with gr.Row():
                            field_transaction = gr.Dropdown(
                                choices=[],
                                label="所属交易",
                                info="决定该字段写入哪笔交易的请求或应答结构。",
                            )
                            field_direction = gr.Radio(
                                choices=[
                                    ("请求 - 外部系统发送给本系统", "REQUEST"),
                                    ("应答 - 本系统返回给外部系统", "RESPONSE"),
                                ],
                                value="REQUEST",
                                label="字段方向",
                            )
                            field_create_empty = gr.Checkbox(
                                label="仅创建当前交易字段表",
                                info="仅在文档确实没有任何字段可录入时使用；不会虚构字段。",
                            )
                        with gr.Row():
                            field_name = gr.Textbox(
                                label="字段名称",
                                placeholder="例如 ZXBH",
                                info="必须保持接口文档中的原始大小写，AI 不会改写标识符。",
                            )
                            field_description = gr.Textbox(
                                label="字段描述",
                                placeholder="例如 征信编号",
                                info="说明该值的业务含义，会进入生成代码的字段注释。",
                            )
                            field_document_type = gr.Textbox(
                                label="文档原始类型",
                                placeholder="例如 Char(15)",
                                info="保留文档原文，供类型归一化和审计对照使用。",
                            )
                        gr.Markdown(
                            "##### 程序应该用什么类型保存这个值？\n"
                            "这会直接决定生成 Java 字段的类型。选错可能造成数字精度丢失、日期无法解析或二进制内容被当成普通文本。"
                        )
                        field_target_type = gr.Dropdown(
                            choices=list(FIELD_TARGET_TYPES), label="选择一个已有目标类型"
                        )
                        field_target_type_custom = gr.Textbox(
                            label="或描述这个字段里装的是什么",
                            placeholder="Type something...",
                            info="例如“带两位小数的金额”。AI 会转换为 IR 允许的目标类型。",
                        )
                        field_required = gr.Checkbox(
                            label="这个字段是否必填",
                            info="勾选后，缺少该字段的请求会被校验为不完整。",
                        )
                        field_required_custom = gr.Textbox(
                            label="或描述文档中的必填规则",
                            placeholder="Type something...",
                            info="例如“条件必填”或“文档明确写了否”，AI 会转换为布尔值供你复核。",
                        )
                        with gr.Row():
                            field_length = gr.Number(
                                label="最大长度", precision=0, minimum=1
                            )
                            field_precision = gr.Number(
                                label="数字总位数", precision=0, minimum=1
                            )
                            field_scale = gr.Number(
                                label="小数位数", precision=0, minimum=0
                            )
                        with gr.Row():
                            field_length_custom = gr.Textbox(
                                label="或描述长度", placeholder="Type something..."
                            )
                            field_precision_custom = gr.Textbox(
                                label="或描述数字精度", placeholder="Type something..."
                            )
                            field_scale_custom = gr.Textbox(
                                label="或描述小数位", placeholder="Type something..."
                            )
                        field_item_type = gr.Dropdown(
                            choices=list(FIELD_ITEM_TYPES),
                            label="数组元素类型",
                            visible=False,
                        )
                        field_item_type_custom = gr.Textbox(
                            label="或描述数组中每一项的类型",
                            placeholder="Type something...",
                            info="仅当目标类型是 ARRAY 时使用。",
                        )
                        with gr.Row():
                            field_note = gr.Textbox(
                                label="备注",
                                info="记录文档中的补充约束，不会被当成可执行代码。",
                            )
                            field_code_dimension = gr.Textbox(
                                label="码值维度",
                                placeholder="例如 DIMENSION_5_1",
                                info="把字段连接到对应码表；名称必须与码表维度一致。",
                            )
                            field_format_hint = gr.Textbox(
                                label="格式",
                                placeholder="例如 yyyyMMdd",
                                info="影响日期、金额等值的解析与输出格式。",
                            )
                        field_preview = gr.Button("生成确认预览", variant="primary")
                    with gr.Group(
                        visible=False,
                        elem_id="field-guidance-review",
                        elem_classes=["workflow-scroll-target"],
                    ) as field_guidance_review:
                        field_guidance_summary = gr.Markdown()
                        with gr.Row():
                            field_guidance_edit = gr.Button("返回修改")
                            field_guidance_confirm = gr.Button(
                                "确认并写入 IR", variant="primary"
                            )

                with gr.Group(
                    visible=False,
                    elem_id="code-confirmation-group",
                    elem_classes=[
                        "workflow-scroll-target",
                        "confirmation-workbench",
                    ],
                ) as code_confirmation_group:
                    with gr.Group(
                        elem_id="code-guidance-questions",
                        elem_classes=["workflow-scroll-target"],
                    ) as code_guidance_questions:
                        gr.Markdown(
                            "#### 这张代码表描述的是输入值还是输出值，影响哪些交易？\n"
                            "角色决定系统是在接收时识别这些代码，还是在返回时生成这些代码；作用域决定它能被全部交易复用，"
                            "还是只服务于指定交易。代码本身必须保持文档原值，不能让 AI 猜测或改写。"
                        )
                        with gr.Accordion(
                            "查看AI找到的文档依据",
                            open=False,
                            elem_classes=["fixed-scroll-accordion"],
                        ):
                            code_confirmation_evidence = gr.Markdown(
                                elem_id="confirmation-evidence-code-tables"
                            )
                        with gr.Row():
                            code_target = gr.Dropdown(
                                choices=[("新增码表", "__new__")],
                                value="__new__",
                                label="要补充的码表",
                            )
                            code_set_id = gr.Textbox(
                                label="码表 ID",
                                placeholder="例如 DOCUMENT_TYPE_SOURCE",
                                info="程序内部稳定标识；修改后会影响字段与码表的引用关系。",
                            )
                            code_dimension_name = gr.Textbox(
                                label="维度名称",
                                placeholder="例如 DOCUMENT_TYPE",
                                info="字段通过该名称引用码表，必须保持唯一且一致。",
                            )
                        code_dimension_description = gr.Textbox(
                            label="维度描述",
                            placeholder="例如 证件类型",
                            info="面向人说明这组代码代表什么。",
                        )
                        code_role = gr.Radio(
                            choices=[
                                ("SOURCE - 识别对方传入的原始代码", "SOURCE"),
                                ("TARGET - 生成本系统对外输出的目标代码", "TARGET"),
                            ],
                            label="码表角色",
                        )
                        code_role_custom = gr.Textbox(
                            label="或描述代码从哪里来、要到哪里去",
                            placeholder="Type something...",
                            info="AI 只会转换为 SOURCE 或 TARGET，转换结果会先展示。",
                        )
                        code_scope = gr.Radio(
                            choices=[
                                ("GLOBAL - 全部交易共用，减少重复配置", "GLOBAL"),
                                ("TRANSACTION - 仅指定交易使用，避免同码异义", "TRANSACTION"),
                            ],
                            label="选择作用范围",
                        )
                        code_scope_custom = gr.Textbox(
                            label="或描述哪些交易能使用它",
                            placeholder="Type something...",
                            info="AI 会转换为全局或交易级作用域。",
                        )
                        code_transactions = gr.CheckboxGroup(
                            choices=[],
                            label="交易级码表适用交易",
                            visible=False,
                        )
                        code_values = gr.Dataframe(
                            headers=["代码", "含义"],
                            datatype=["str", "str"],
                            type="array",
                            row_count=(1, "dynamic"),
                            col_count=(2, "fixed"),
                            label="文档中的码值",
                            interactive=True,
                        )
                        gr.Markdown(
                            "代码和含义将按你看到的内容原样进入 IR；AI 不会补造缺失码值。"
                        )
                        code_preview = gr.Button("生成确认预览", variant="primary")
                    with gr.Group(
                        visible=False,
                        elem_id="code-guidance-review",
                        elem_classes=["workflow-scroll-target"],
                    ) as code_guidance_review:
                        code_guidance_summary = gr.Markdown()
                        with gr.Row():
                            code_guidance_edit = gr.Button("返回修改")
                            code_guidance_confirm = gr.Button(
                                "确认并写入 IR", variant="primary"
                            )

                with gr.Group(
                    visible=False,
                    elem_id="crypto-confirmation-group",
                    elem_classes=[
                        "workflow-scroll-target",
                        "confirmation-workbench",
                    ],
                ) as crypto_confirmation_group:
                    with gr.Group(
                        elem_id="crypto-guidance-questions",
                        elem_classes=["workflow-scroll-target"],
                    ) as crypto_guidance_questions:
                        gr.Markdown(
                            "#### 关键决策：这些交易采用哪种加密方案？\n"
                            "方案决定是否使用 SM2 传递临时 SM4 密钥、是否直接使用固定 SM4 密钥，以及需要准备哪些密钥引用。"
                            "节点①读到了算法线索；请确认方案，再快速核对下方部署配置。"
                        )
                        with gr.Accordion(
                            "查看AI找到的文档依据",
                            open=False,
                            elem_classes=["fixed-scroll-accordion"],
                        ):
                            crypto_confirmation_evidence = gr.Markdown(
                                elem_id="confirmation-evidence-cryptography"
                            )
                        crypto_targets = gr.CheckboxGroup(
                            choices=[],
                            label="这些交易使用同一套加密策略",
                        )
                        crypto_scheme = gr.Radio(
                            choices=[
                                ("不加密 - 只适用于文档明确说明明文传输", "NONE"),
                                ("SM2+SM4 数字信封 - 每次报文生成临时 SM4 密钥，再用对端 SM2 公钥保护", "ENVELOPE_SM2_SM4"),
                                ("固定 SM4-ECB - 双方预先配置同一把对称密钥，部署简单但密钥轮换影响更大", "STATIC_SM4_ECB"),
                            ],
                            label="加密方案",
                        )
                        crypto_scheme_custom = gr.Textbox(
                            label="或描述文档中的加密过程",
                            placeholder="Type something...",
                            info="AI 只会转换为 IR 支持的三种方案，结果会先给你确认。",
                            interactive=True,
                            elem_id="crypto-scheme-custom",
                        )
                        crypto_mode_confirmed = gr.Markdown(visible=False)
                        with gr.Group() as crypto_mode_question:
                            gr.Markdown(
                                "##### 加密时每一组数据应该如何衔接？\n"
                                "这会改变加密和解密的实现方式；若文档没有给出唯一答案，需要你确认。"
                            )
                            crypto_mode = gr.Radio(
                                choices=list(GUIDED_CRYPTO_MODE_CHOICES),
                                label="选择分组模式",
                            )
                            crypto_mode_custom = gr.Textbox(
                                label="或直接描述你的判断",
                                placeholder="Type something...",
                                info="AI 会转换为 IR 允许的枚举值，并在写入前展示预览。",
                                interactive=True,
                                elem_id="crypto-mode-custom",
                            )
                        gr.Markdown(
                            "##### 配置元数据（快速核对）\n"
                            "以下项只写入配置或部署占位，不改变代码整体结构。"
                        )
                        crypto_defer_deployment = gr.Checkbox(
                            label="缺少的部署参数使用待部署占位",
                            info="不伪造密钥和引用名；已从文档确认的值仍会保留。",
                        )
                        with gr.Row():
                            crypto_encoding = gr.Dropdown(
                                choices=list(GUIDED_CIPHERTEXT_ENCODING_CHOICES),
                                label="密文编码",
                                info="决定二进制密文以 BASE64 或 HEX 文本写入报文。",
                            )
                            crypto_key_reference_type = gr.Dropdown(
                                choices=list(REFERENCE_TYPE_CHOICES),
                                value="SECRET_ALIAS",
                                label="密钥引用类型",
                                info="指定运行时从配置、环境变量或密钥服务查找别名。",
                            )
                        crypto_encoding_custom = gr.Textbox(visible=False)
                        crypto_key_reference_type_custom = gr.Textbox(visible=False)
                        with gr.Row():
                            crypto_global_reference_type = gr.Dropdown(
                                choices=list(REFERENCE_TYPE_CHOICES),
                                value="CONFIG_ITEM",
                                label="全局开关引用类型",
                                info="只决定整个应用从哪类配置源读取加密开关。",
                            )
                            crypto_global_reference_name = gr.Textbox(
                                label="全局开关引用名",
                                placeholder="例如 adapter.crypto.enabled",
                                info="只填配置键名或环境变量名，不填真实密钥。",
                            )
                        crypto_global_reference_type_custom = gr.Textbox(visible=False)
                        with gr.Row():
                            crypto_enabled_reference_type = gr.Dropdown(
                                choices=list(REFERENCE_TYPE_CHOICES),
                                value="CONFIG_ITEM",
                                label="策略开关引用类型",
                                info="只决定当前交易策略从哪类配置源读取开关。",
                            )
                            crypto_enabled_reference_name = gr.Textbox(
                                label="策略开关引用名",
                                placeholder="例如 adapter.crypto.policy-enabled",
                                info="只写入策略开关的配置名称。",
                            )
                        crypto_enabled_reference_type_custom = gr.Textbox(visible=False)
                        with gr.Group(visible=False) as crypto_envelope_group:
                            with gr.Row():
                                crypto_peer_public_key_name = gr.Textbox(
                                    label="对端公钥别名",
                                    placeholder="例如 gjj/peer-public-key",
                                    info="只写入部署环境中的公钥引用名。",
                                )
                                crypto_self_private_key_name = gr.Textbox(
                                    label="本方私钥别名",
                                    placeholder="例如 gjj/self-private-key",
                                    info="只写入部署环境中的私钥引用名。",
                                )
                                crypto_session_key_length = gr.Dropdown(
                                    choices=list(SESSION_KEY_LENGTH_CHOICES),
                                    label="会话密钥字节数",
                                    allow_custom_value=True,
                                    info="16 字节对应 SM4 标准 128 位密钥，必须与对端一致。",
                                )
                            crypto_session_key_length_custom = gr.Textbox(visible=False)
                        with gr.Group(visible=False) as crypto_static_group:
                            crypto_static_symmetric_key_name = gr.Textbox(
                                label="静态对称密钥别名",
                                placeholder="例如 gjj/static-sm4-key",
                                info="只能填写密钥引用名，不能粘贴真实 SM4 密钥。",
                            )
                        crypto_preview = gr.Button("生成确认预览", variant="primary")
                    with gr.Group(
                        visible=False,
                        elem_id="crypto-guidance-review",
                        elem_classes=["workflow-scroll-target"],
                    ) as crypto_guidance_review:
                        crypto_guidance_summary = gr.Markdown()
                        with gr.Row():
                            crypto_guidance_edit = gr.Button("返回修改")
                            crypto_guidance_confirm = gr.Button(
                                "确认并写入 IR", variant="primary"
                            )

                with gr.Group(
                    visible=False,
                    elem_id="communication-confirmation-group",
                    elem_classes=[
                        "workflow-scroll-target",
                        "confirmation-workbench",
                    ],
                ) as communication_confirmation_group:
                    with gr.Group(
                        elem_id="communication-guidance-questions",
                        elem_classes=["workflow-scroll-target"],
                    ) as communication_guidance_questions:
                        gr.Markdown(
                            "#### 关键决策：报文怎样进入系统并找到对应交易？\n"
                            "入口类型决定使用 HTTP 还是 Socket；报文格式和字符集决定字节如何还原成字段；"
                            "路由策略决定请求交给哪个处理器。任何一项与对方不一致，都可能导致报文无法接收或路由到错误交易。"
                        )
                        with gr.Accordion(
                            "查看AI找到的文档依据",
                            open=False,
                            elem_classes=["fixed-scroll-accordion"],
                        ):
                            communication_confirmation_evidence = gr.Markdown(
                                elem_id="confirmation-evidence-communications"
                            )
                        communication_targets = gr.CheckboxGroup(
                            choices=[], label="这些交易使用同一套通讯约定"
                        )
                        communication_entry_confirmed = gr.Markdown(visible=False)
                        with gr.Group() as communication_entry_question:
                            communication_entry_type = gr.Radio(
                                choices=[
                                    ("HTTP - 对方按 URL 发起请求，适合 JSON/XML 接口", "HTTP"),
                                    ("SOCKET - 双方保持网络连接，需要自行确定报文边界", "SOCKET"),
                                ],
                                label="选择入口类型",
                            )
                            communication_entry_type_custom = gr.Textbox(
                                label="或描述双方如何建立连接",
                                placeholder="Type something...",
                                interactive=True,
                                elem_id="communication-entry-custom",
                            )
                        communication_format_confirmed = gr.Markdown(visible=False)
                        with gr.Group() as communication_format_question:
                            gr.Markdown(
                                "##### 报文内容采用什么格式？\n"
                                "选择 JSON 或 XML 会决定生成哪一种编解码器。"
                            )
                            communication_format = gr.Radio(
                                choices=[
                                    ("JSON - 键值结构简洁，适合 HTTP API", "JSON"),
                                    ("XML - 标签结构明确，适合既有金融报文或 SOAP", "XML"),
                                ],
                                label="选择报文格式",
                            )
                            communication_format_custom = gr.Textbox(
                                label="或描述文档中的报文样子",
                                placeholder="Type something...",
                                interactive=True,
                                elem_id="communication-format-custom",
                            )
                        gr.Markdown(
                            "##### 收到报文后按什么规则找到处理逻辑？\n"
                            "路由策略决定入口收到报文后，把它交给哪一段处理逻辑。"
                        )
                        communication_routing_guidance = gr.Markdown(
                            _communication_routing_guidance(None, {}),
                            elem_id="communication-routing-guidance",
                        )
                        communication_routing = gr.Radio(
                            choices=[
                                (
                                    "METHOD_LEVEL - 按接口方法名逐一路由，每个方法独立处理；适合方法较少、粒度清晰的场景",
                                    "METHOD_LEVEL",
                                ),
                                (
                                    "DIRECT_MANAGER - 跳过方法级路由，由管理器统一分发；适合方法较多、分发逻辑集中管理的场景",
                                    "DIRECT_MANAGER",
                                ),
                                (
                                    "TRANSACTION_CODE - 从报文交易码决定处理器；Socket 入口固定使用",
                                    "TRANSACTION_CODE",
                                ),
                            ],
                            label="选择路由策略",
                        )
                        communication_routing_custom = gr.Textbox(
                            label="或描述收到请求后如何分发",
                            placeholder="Type something...",
                            interactive=True,
                            elem_id="communication-routing-custom",
                        )
                        gr.Markdown(
                            "##### 配置元数据（快速核对）\n"
                            "以下项只用于报文解码和部署配置，不改变工程分层结构。"
                        )
                        communication_charset = gr.Dropdown(
                            choices=list(CHARACTER_ENCODINGS),
                            label="字符集",
                            info="决定中文如何转换为字节；与对端不一致会产生乱码或长度错误。",
                            interactive=True,
                        )
                        communication_charset_custom = gr.Textbox(visible=False)
                        with gr.Group(visible=False) as communication_http_group:
                            with gr.Row():
                                communication_endpoint = gr.Textbox(
                                    label="端点路径模板",
                                    placeholder="/{transactionCode}",
                                    info="{transactionCode} 会在生成时替换为具体交易码，用于避免多笔交易的接口地址冲突。",
                                    interactive=True,
                                )
                                communication_content_type = gr.Dropdown(
                                    choices=list(HTTP_CONTENT_TYPES),
                                    label="Content-Type",
                                    info="决定报文按 JSON、XML 还是普通文本解析，必须与实际正文格式一致。",
                                    interactive=True,
                                )
                            communication_endpoint_custom = gr.Textbox(visible=False)
                            communication_content_type_custom = gr.Textbox(visible=False)
                        with gr.Group(visible=False) as communication_socket_group:
                            gr.Markdown(
                                "##### 连续的 Socket 字节流怎样切分成一条条报文？\n"
                                "长度头最稳定；分隔符适合文本协议；固定长度只适用于每条报文严格等长的协议。"
                            )
                            communication_framing = gr.Radio(
                                choices=[
                                    ("LENGTH_PREFIXED - 报文前先写长度，能安全承载任意正文", "LENGTH_PREFIXED"),
                                    ("DELIMITER_TERMINATED - 遇到约定分隔符结束，正文不能含该分隔符", "DELIMITER_TERMINATED"),
                                    ("FIXED_LENGTH - 每条报文固定字节数，不足或超长都无法解析", "FIXED_LENGTH"),
                                ],
                                label="选择分帧方式",
                            )
                            communication_framing_custom = gr.Textbox(
                                label="或描述对方如何标记报文结束",
                                placeholder="Type something...",
                                interactive=True,
                                elem_id="communication-framing-custom",
                            )
                            communication_transaction_field = gr.Dropdown(
                                choices=["transactionCode", "JYDM", "JYLSH"],
                                label="交易码字段",
                                allow_custom_value=True,
                                info="指定 Socket 报文中用于选择处理器的原始字段名。",
                                interactive=True,
                            )
                            communication_transaction_field_custom = gr.Textbox(
                                visible=False
                            )
                            with gr.Group(visible=False) as socket_length_group:
                                communication_length_header = gr.Dropdown(
                                    choices=[2, 4, 8],
                                    label="长度头字节数",
                                    allow_custom_value=True,
                                    info="决定报文前缀用几个字节表示正文长度。",
                                )
                                communication_length_header_custom = gr.Textbox(visible=False)
                            with gr.Group(visible=False) as socket_delimiter_group:
                                communication_delimiter = gr.Textbox(
                                    label="报文分隔符",
                                    placeholder="例如 \\n 或 |",
                                    info="分隔符不能与正文中可能出现的内容冲突。",
                                )
                                communication_delimiter_custom = gr.Textbox(visible=False)
                            with gr.Group(visible=False) as socket_fixed_group:
                                communication_fixed_length = gr.Number(
                                    label="固定报文字节数",
                                    precision=0,
                                    minimum=1,
                                    info="每条报文必须严格等长，不足或超长都无法正确分帧。",
                                )
                                communication_fixed_length_custom = gr.Textbox(visible=False)
                        communication_preview = gr.Button(
                            "生成确认预览", variant="primary"
                        )
                    with gr.Group(
                        visible=False,
                        elem_id="communication-guidance-review",
                        elem_classes=["workflow-scroll-target"],
                    ) as communication_guidance_review:
                        communication_guidance_summary = gr.Markdown()
                        with gr.Row():
                            communication_guidance_edit = gr.Button("返回修改")
                            communication_guidance_confirm = gr.Button(
                                "确认并写入 IR", variant="primary"
                            )

                unified_continue_button = gr.Button(
                    "确认并继续生成、验证",
                    variant="primary",
                    elem_id="unified-continue-action",
                    elem_classes=["workflow-scroll-target", "primary-cta"],
                )

            with gr.Group(
                visible=False,
                elem_id="unified-result-panel",
                elem_classes=["workflow-scroll-target", "workspace-band"],
            ) as unified_result_panel:
                unified_validation_summary = gr.Markdown()
                unified_validation_checks = gr.Dataframe(
                    headers=VALIDATION_HEADERS,
                    datatype=["str", "str", "str", "number", "str"],
                    label="验证报告摘要",
                    elem_id="validation-gates-table",
                    interactive=False,
                    wrap=True,
                    column_widths=["14%", "42%", "9%", "9%", "26%"],
                )
                with gr.Accordion(
                    "javac 编译器详细错误（验证未通过）",
                    open=False,
                    visible=False,
                    elem_classes=[
                        "fixed-scroll-accordion",
                        "single-table-scroll-accordion",
                    ],
                ) as unified_validation_diagnostics_panel:
                    unified_validation_diagnostics = gr.Dataframe(
                        headers=VALIDATION_DIAGNOSTIC_HEADERS,
                        datatype=["str", "str", "number", "str"],
                        label="javac 编译器详细错误",
                        height=260,
                        interactive=False,
                        wrap=True,
                    )
                unified_project_path = gr.Textbox(
                    label="生成工程目录", interactive=False
                )
                unified_generated_files_summary = gr.Markdown()
                unified_key_generated_files = gr.Dataframe(
                    headers=GENERATED_FILE_HEADERS,
                    datatype=["str", "str"],
                    label="关键工程文件",
                    interactive=False,
                    wrap=True,
                )
                with gr.Accordion(
                    "点击查看全部生成文件路径",
                    open=False,
                    elem_classes=[
                        "fixed-scroll-accordion",
                        "single-table-scroll-accordion",
                        "generated-files-scroll-accordion",
                    ],
                ) as unified_generated_files_panel:
                    unified_generated_files = gr.Dataframe(
                        headers=GENERATED_FILE_HEADERS,
                        datatype=["str", "str"],
                        label="生成的工程文件",
                        height=520,
                        interactive=False,
                        wrap=True,
                    )
                with gr.Row():
                    unified_project_download = gr.File(label="下载生成工程")
                    unified_workflow_report = gr.File(label="下载工作流报告")
                    unified_validation_report = gr.File(label="下载验证报告")
                with gr.Accordion(
                    "查看生成模板",
                    open=False,
                    elem_classes=["fixed-scroll-accordion"],
                ):
                    gr.Markdown(TEMPLATE_OVERVIEW)

            unified_group_editors = [
                unified_transactions,
                unified_fields,
                unified_codes,
                unified_crypto,
                unified_communications,
            ]
            confirmation_form_fields = [
                transaction_targets,
                transaction_entry_type,
                field_transaction,
                field_direction,
                field_name,
                field_description,
                field_document_type,
                field_target_type,
                field_required,
                field_length,
                field_precision,
                field_scale,
                field_item_type,
                field_note,
                field_code_dimension,
                field_format_hint,
                field_create_empty,
                code_target,
                code_set_id,
                code_dimension_name,
                code_dimension_description,
                code_role,
                code_scope,
                code_transactions,
                code_values,
                crypto_targets,
                crypto_global_reference_type,
                crypto_global_reference_name,
                crypto_scheme,
                crypto_enabled_reference_type,
                crypto_enabled_reference_name,
                crypto_mode,
                crypto_encoding,
                crypto_key_reference_type,
                crypto_peer_public_key_name,
                crypto_self_private_key_name,
                crypto_static_symmetric_key_name,
                crypto_session_key_length,
                communication_targets,
                communication_entry_type,
                communication_format,
                communication_charset,
                communication_routing,
                communication_endpoint,
                communication_content_type,
                communication_framing,
                communication_transaction_field,
                communication_length_header,
                communication_delimiter,
                communication_fixed_length,
            ]
            confirmation_panel_outputs = [
                transaction_confirmation_group,
                field_confirmation_group,
                code_confirmation_group,
                crypto_confirmation_group,
                communication_confirmation_group,
                unified_cross_status,
            ]
            confirmation_subgroup_outputs = [
                crypto_envelope_group,
                crypto_static_group,
                communication_http_group,
                communication_socket_group,
                socket_length_group,
                socket_delimiter_group,
                socket_fixed_group,
                crypto_defer_deployment,
            ]
            confirmation_apply_outputs = [
                unified_ir_state,
                unified_pending_state,
                unified_pending_table,
                unified_pending_item,
                unified_confirmation_summary,
                *unified_group_editors,
                unified_continue_button,
                unified_status,
            ]
            transaction_guidance_reset_outputs = [
                transaction_guidance_state,
                transaction_guidance_questions,
                transaction_guidance_review,
                transaction_guidance_summary,
                transaction_entry_type_custom,
            ]
            field_guidance_reset_outputs = [
                field_guidance_state,
                field_guidance_questions,
                field_guidance_review,
                field_guidance_summary,
                field_target_type_custom,
                field_required_custom,
                field_length_custom,
                field_precision_custom,
                field_scale_custom,
                field_item_type_custom,
            ]
            code_guidance_reset_outputs = [
                code_guidance_state,
                code_guidance_questions,
                code_guidance_review,
                code_guidance_summary,
                code_role_custom,
                code_scope_custom,
            ]
            crypto_guidance_reset_outputs = [
                crypto_guidance_state,
                crypto_guidance_questions,
                crypto_guidance_review,
                crypto_guidance_summary,
                crypto_global_reference_type_custom,
                crypto_scheme_custom,
                crypto_enabled_reference_type_custom,
                crypto_mode_custom,
                crypto_encoding_custom,
                crypto_key_reference_type_custom,
                crypto_session_key_length_custom,
            ]
            communication_guidance_reset_outputs = [
                communication_guidance_state,
                communication_guidance_questions,
                communication_guidance_review,
                communication_guidance_summary,
                communication_entry_type_custom,
                communication_format_custom,
                communication_charset_custom,
                communication_routing_custom,
                communication_endpoint_custom,
                communication_content_type_custom,
                communication_framing_custom,
                communication_transaction_field_custom,
                communication_length_header_custom,
                communication_delimiter_custom,
                communication_fixed_length_custom,
            ]
            transaction_guidance_confirm_outputs = [
                *confirmation_apply_outputs,
                transaction_guidance_state,
                transaction_guidance_review,
                transaction_guidance_questions,
                transaction_guidance_summary,
                transaction_entry_type_custom,
            ]
            field_guidance_confirm_outputs = [
                *confirmation_apply_outputs,
                field_guidance_state,
                field_guidance_review,
                field_guidance_questions,
                field_guidance_summary,
                field_target_type_custom,
                field_required_custom,
                field_length_custom,
                field_precision_custom,
                field_scale_custom,
                field_item_type_custom,
            ]
            code_guidance_confirm_outputs = [
                *confirmation_apply_outputs,
                code_guidance_state,
                code_guidance_review,
                code_guidance_questions,
                code_guidance_summary,
                code_role_custom,
                code_scope_custom,
            ]
            crypto_guidance_confirm_outputs = [
                *confirmation_apply_outputs,
                crypto_guidance_state,
                crypto_guidance_review,
                crypto_guidance_questions,
                crypto_guidance_summary,
                crypto_global_reference_type_custom,
                crypto_scheme_custom,
                crypto_enabled_reference_type_custom,
                crypto_mode_custom,
                crypto_encoding_custom,
                crypto_key_reference_type_custom,
                crypto_session_key_length_custom,
            ]
            communication_guidance_confirm_outputs = [
                *confirmation_apply_outputs,
                communication_guidance_state,
                communication_guidance_review,
                communication_guidance_questions,
                communication_guidance_summary,
                communication_entry_type_custom,
                communication_format_custom,
                communication_charset_custom,
                communication_routing_custom,
                communication_endpoint_custom,
                communication_content_type_custom,
                communication_framing_custom,
                communication_transaction_field_custom,
                communication_length_header_custom,
                communication_delimiter_custom,
                communication_fixed_length_custom,
            ]
            extraction_preview_outputs = [
                unified_transaction_preview,
                unified_field_transaction_filter,
                unified_field_preview,
                unified_code_dimension_filter,
                unified_code_preview,
            ]
            confirmation_evidence_outputs = [
                transaction_confirmation_evidence,
                field_confirmation_evidence,
                code_confirmation_evidence,
                crypto_confirmation_evidence,
                communication_confirmation_evidence,
            ]
            document_confirmed_decision_outputs = [
                transaction_entry_confirmed,
                transaction_entry_question,
                transaction_entry_type,
                crypto_mode_confirmed,
                crypto_mode_question,
                crypto_mode,
                communication_entry_confirmed,
                communication_entry_question,
                communication_entry_type,
                communication_format_confirmed,
                communication_format_question,
                communication_format,
            ]

            integration_reset_outputs = [
                integration_context,
                integration_status,
                integration_ai_reading,
                integration_placements,
                integration_selected_row,
                integration_table_status,
                integration_template_download,
                integration_confirm_button,
                unified_document,
                unified_session,
                unified_pending_state,
                unified_ir_state,
                unified_confirmation_panel,
                unified_result_panel,
                unified_continue_button,
                unified_status,
                unified_progress,
                integration_confirmed_anchor,
            ]
            task_mode.change(
                _task_mode_updates,
                inputs=[task_mode, unified_session],
                outputs=[
                    integration_panel,
                    integration_archive,
                    *integration_reset_outputs,
                ],
            )
            integration_archive.change(
                _reset_integration_archive_state,
                inputs=[integration_archive, unified_session],
                outputs=integration_reset_outputs,
            )
            integration_analysis_event = integration_analyze_button.click(
                _reset_integration_archive_state,
                inputs=[integration_archive, unified_session],
                outputs=integration_reset_outputs,
            )
            integration_analysis_event.then(
                _run_integration_distillation,
                inputs=[integration_archive],
                outputs=[
                    integration_context,
                    integration_status,
                    integration_ai_reading,
                    integration_placements,
                    integration_template_download,
                    integration_confirm_button,
                    integration_selected_row,
                    integration_table_status,
                ],
            )
            integration_placements.select(
                _select_integration_placement,
                outputs=[integration_selected_row, integration_table_status],
            )
            integration_delete_row_button.click(
                _delete_integration_placement,
                inputs=[integration_placements, integration_selected_row],
                outputs=[
                    integration_placements,
                    integration_selected_row,
                    integration_table_status,
                ],
            )
            integration_confirmation_event = integration_confirm_button.click(
                _confirm_integration_for_web,
                inputs=[integration_context, integration_placements],
                outputs=[
                    integration_status,
                    integration_context,
                    unified_document,
                    unified_status,
                    integration_confirmed_anchor,
                ],
            )
            _scroll_after(
                integration_confirmation_event,
                "integration-confirmed-anchor",
            )

            upload_event = unified_document.upload(
                _run_unified_extraction,
                inputs=[unified_document, task_mode, integration_context],
                outputs=[
                    unified_session,
                    unified_status,
                    *unified_group_editors,
                    unified_pending_table,
                    unified_pending_item,
                    unified_confirmation_summary,
                    unified_pending_state,
                    unified_confirmation_panel,
                    unified_result_panel,
                    unified_continue_button,
                    unified_ir_state,
                    unified_progress,
                    unified_consistency_table,
                    *confirmation_evidence_outputs,
                ],
            )
            upload_event.then(
                _consistency_review_summary,
                inputs=[unified_consistency_table],
                outputs=[unified_consistency_summary],
            )
            confirmation_initialization_event = upload_event.then(
                _initialize_confirmation_forms,
                inputs=[unified_ir_state, unified_pending_state],
                outputs=[
                    *confirmation_form_fields,
                    *confirmation_panel_outputs,
                    *confirmation_subgroup_outputs,
                ],
            )
            confirmation_initialization_event.then(
                lambda: _reset_group_guidance(1),
                outputs=transaction_guidance_reset_outputs,
            )
            confirmation_initialization_event.then(
                lambda: _reset_group_guidance(6),
                outputs=field_guidance_reset_outputs,
            )
            confirmation_initialization_event.then(
                lambda: _reset_group_guidance(2),
                outputs=code_guidance_reset_outputs,
            )
            confirmation_initialization_event.then(
                _communication_routing_guidance,
                inputs=[
                    unified_document,
                    unified_ir_state,
                    communication_entry_type,
                ],
                outputs=[communication_routing_guidance],
            )
            confirmation_initialization_event.then(
                _reset_crypto_guidance,
                inputs=[crypto_scheme],
                outputs=crypto_guidance_reset_outputs,
            )
            confirmation_initialization_event.then(
                lambda: _reset_group_guidance(11),
                outputs=communication_guidance_reset_outputs,
            )
            confirmation_initialization_event.then(
                _document_confirmed_decision_updates,
                inputs=[unified_document, unified_ir_state, unified_pending_state],
                outputs=document_confirmed_decision_outputs,
            )
            confirmation_initialization_event.then(
                _render_current_field_evidence,
                inputs=[
                    unified_document,
                    unified_ir_state,
                    field_transaction,
                    field_direction,
                    field_name,
                ],
                outputs=[field_confirmation_evidence],
            )
            confirmation_initialization_event.then(
                _render_current_code_evidence,
                inputs=[unified_document, unified_ir_state, code_target],
                outputs=[code_confirmation_evidence],
            )
            upload_event.then(
                _extraction_preview_updates,
                inputs=[
                    unified_ir_state,
                    unified_field_transaction_filter,
                    unified_code_dimension_filter,
                ],
                outputs=extraction_preview_outputs,
            )
            unified_field_transaction_filter.input(
                _field_preview_rows,
                inputs=[unified_ir_state, unified_field_transaction_filter],
                outputs=[unified_field_preview],
            )
            unified_code_dimension_filter.input(
                _code_preview_rows,
                inputs=[unified_ir_state, unified_code_dimension_filter],
                outputs=[unified_code_preview],
            )

            transaction_preview_event = transaction_preview.click(
                _prepare_transaction_confirmation_preview,
                inputs=[
                    unified_ir_state,
                    unified_pending_state,
                    transaction_targets,
                    transaction_entry_type,
                    transaction_entry_type_custom,
                ],
                outputs=[
                    transaction_guidance_state,
                    transaction_guidance_summary,
                    transaction_guidance_review,
                    transaction_guidance_questions,
                ],
            )
            _scroll_after(transaction_preview_event, "transaction-guidance-review")
            transaction_edit_event = transaction_guidance_edit.click(
                _edit_group_guidance,
                outputs=[
                    transaction_guidance_state,
                    transaction_guidance_review,
                    transaction_guidance_questions,
                    transaction_guidance_summary,
                ],
            )
            _scroll_after(transaction_edit_event, "transaction-guidance-questions")
            transaction_event = transaction_guidance_confirm.click(
                _confirm_transaction_guidance,
                inputs=[
                    transaction_guidance_state,
                    unified_ir_state,
                    unified_pending_state,
                ],
                outputs=transaction_guidance_confirm_outputs,
            )

            field_preview_event = field_preview.click(
                _prepare_field_confirmation_preview,
                inputs=[
                    unified_ir_state,
                    unified_pending_state,
                    field_transaction,
                    field_direction,
                    field_name,
                    field_description,
                    field_document_type,
                    field_target_type,
                    field_target_type_custom,
                    field_required,
                    field_required_custom,
                    field_length,
                    field_length_custom,
                    field_precision,
                    field_precision_custom,
                    field_scale,
                    field_scale_custom,
                    field_item_type,
                    field_item_type_custom,
                    field_note,
                    field_code_dimension,
                    field_format_hint,
                    field_create_empty,
                ],
                outputs=[
                    field_guidance_state,
                    field_guidance_summary,
                    field_guidance_review,
                    field_guidance_questions,
                ],
            )
            _scroll_after(field_preview_event, "field-guidance-review")
            field_edit_event = field_guidance_edit.click(
                _edit_group_guidance,
                outputs=[
                    field_guidance_state,
                    field_guidance_review,
                    field_guidance_questions,
                    field_guidance_summary,
                ],
            )
            _scroll_after(field_edit_event, "field-guidance-questions")
            field_event = field_guidance_confirm.click(
                _confirm_field_guidance,
                inputs=[field_guidance_state, unified_ir_state, unified_pending_state],
                outputs=field_guidance_confirm_outputs,
            )

            code_preview_event = code_preview.click(
                _prepare_code_confirmation_preview,
                inputs=[
                    unified_ir_state,
                    unified_pending_state,
                    code_target,
                    code_set_id,
                    code_dimension_name,
                    code_dimension_description,
                    code_role,
                    code_role_custom,
                    code_scope,
                    code_scope_custom,
                    code_transactions,
                    code_values,
                ],
                outputs=[
                    code_guidance_state,
                    code_guidance_summary,
                    code_guidance_review,
                    code_guidance_questions,
                ],
            )
            _scroll_after(code_preview_event, "code-guidance-review")
            code_edit_event = code_guidance_edit.click(
                _edit_group_guidance,
                outputs=[
                    code_guidance_state,
                    code_guidance_review,
                    code_guidance_questions,
                    code_guidance_summary,
                ],
            )
            _scroll_after(code_edit_event, "code-guidance-questions")
            code_event = code_guidance_confirm.click(
                _confirm_code_guidance,
                inputs=[code_guidance_state, unified_ir_state, unified_pending_state],
                outputs=code_guidance_confirm_outputs,
            )
            crypto_preview_event = crypto_preview.click(
                _prepare_crypto_confirmation_preview,
                inputs=[
                    unified_ir_state,
                    unified_pending_state,
                    crypto_targets,
                    crypto_global_reference_type,
                    crypto_global_reference_type_custom,
                    crypto_global_reference_name,
                    crypto_scheme,
                    crypto_scheme_custom,
                    crypto_enabled_reference_type,
                    crypto_enabled_reference_type_custom,
                    crypto_enabled_reference_name,
                    crypto_mode,
                    crypto_mode_custom,
                    crypto_encoding,
                    crypto_encoding_custom,
                    crypto_key_reference_type,
                    crypto_key_reference_type_custom,
                    crypto_peer_public_key_name,
                    crypto_self_private_key_name,
                    crypto_static_symmetric_key_name,
                    crypto_session_key_length,
                    crypto_session_key_length_custom,
                    crypto_defer_deployment,
                ],
                outputs=[
                    crypto_guidance_state,
                    crypto_guidance_summary,
                    crypto_guidance_review,
                    crypto_guidance_questions,
                ],
            )
            _scroll_after(crypto_preview_event, "crypto-guidance-review")
            crypto_edit_event = crypto_guidance_edit.click(
                _edit_crypto_guidance,
                outputs=[
                    crypto_guidance_state,
                    crypto_guidance_review,
                    crypto_guidance_questions,
                    crypto_guidance_summary,
                ],
            )
            _scroll_after(crypto_edit_event, "crypto-guidance-questions")
            crypto_event = crypto_guidance_confirm.click(
                _confirm_crypto_guidance,
                inputs=[
                    crypto_guidance_state,
                    unified_ir_state,
                    unified_pending_state,
                ],
                outputs=crypto_guidance_confirm_outputs,
            )
            communication_preview_event = communication_preview.click(
                _prepare_communication_confirmation_preview,
                inputs=[
                    unified_ir_state,
                    unified_pending_state,
                    communication_targets,
                    communication_entry_type,
                    communication_entry_type_custom,
                    communication_format,
                    communication_format_custom,
                    communication_charset,
                    communication_charset_custom,
                    communication_routing,
                    communication_routing_custom,
                    communication_endpoint,
                    communication_endpoint_custom,
                    communication_content_type,
                    communication_content_type_custom,
                    communication_framing,
                    communication_framing_custom,
                    communication_transaction_field,
                    communication_transaction_field_custom,
                    communication_length_header,
                    communication_length_header_custom,
                    communication_delimiter,
                    communication_delimiter_custom,
                    communication_fixed_length,
                    communication_fixed_length_custom,
                ],
                outputs=[
                    communication_guidance_state,
                    communication_guidance_summary,
                    communication_guidance_review,
                    communication_guidance_questions,
                ],
            )
            _scroll_after(
                communication_preview_event,
                "communication-guidance-review",
            )
            communication_edit_event = communication_guidance_edit.click(
                _edit_group_guidance,
                outputs=[
                    communication_guidance_state,
                    communication_guidance_review,
                    communication_guidance_questions,
                    communication_guidance_summary,
                ],
            )
            _scroll_after(
                communication_edit_event,
                "communication-guidance-questions",
            )
            communication_event = communication_guidance_confirm.click(
                _confirm_communication_guidance,
                inputs=[
                    communication_guidance_state,
                    unified_ir_state,
                    unified_pending_state,
                ],
                outputs=communication_guidance_confirm_outputs,
            )

            for event in (
                transaction_event,
                field_event,
                code_event,
                crypto_event,
                communication_event,
            ):
                confirmation_refresh_event = event.success(
                    _initialize_confirmation_forms,
                    inputs=[unified_ir_state, unified_pending_state],
                    outputs=[
                        *confirmation_form_fields,
                        *confirmation_panel_outputs,
                        *confirmation_subgroup_outputs,
                    ],
                )
                preview_refresh_event = confirmation_refresh_event.then(
                    _extraction_preview_updates,
                    inputs=[
                        unified_ir_state,
                        unified_field_transaction_filter,
                        unified_code_dimension_filter,
                    ],
                    outputs=extraction_preview_outputs,
                )
                _scroll_after(
                    preview_refresh_event,
                    "transaction-confirmation-group",
                    "field-confirmation-group",
                    "code-confirmation-group",
                    "crypto-confirmation-group",
                    "communication-confirmation-group",
                    "unified-continue-action",
                )

            crypto_scheme_event = crypto_scheme.input(
                _crypto_scheme_updates,
                inputs=[
                    crypto_scheme,
                    crypto_defer_deployment,
                    crypto_scheme_custom,
                ],
                outputs=[
                    crypto_mode,
                    crypto_encoding,
                    crypto_envelope_group,
                    crypto_static_group,
                ],
            )
            crypto_scheme_event.then(
                _reset_crypto_guidance,
                inputs=[crypto_scheme],
                outputs=crypto_guidance_reset_outputs,
            )
            crypto_scheme_custom.input(
                _crypto_scheme_updates,
                inputs=[
                    crypto_scheme,
                    crypto_defer_deployment,
                    crypto_scheme_custom,
                ],
                outputs=[
                    crypto_mode,
                    crypto_encoding,
                    crypto_envelope_group,
                    crypto_static_group,
                ],
            )
            crypto_deployment_event = crypto_defer_deployment.input(
                _crypto_deployment_updates,
                inputs=[
                    crypto_defer_deployment,
                    crypto_scheme,
                    crypto_global_reference_type,
                    crypto_enabled_reference_type,
                    crypto_key_reference_type,
                ],
                outputs=[
                    crypto_global_reference_type,
                    crypto_global_reference_name,
                    crypto_enabled_reference_type,
                    crypto_enabled_reference_name,
                    crypto_mode,
                    crypto_encoding,
                    crypto_key_reference_type,
                    crypto_peer_public_key_name,
                    crypto_self_private_key_name,
                    crypto_static_symmetric_key_name,
                    crypto_session_key_length,
                ],
            )
            crypto_deployment_event.then(
                _reset_crypto_guidance,
                inputs=[crypto_scheme],
                outputs=crypto_guidance_reset_outputs,
            )
            crypto_global_reference_type.input(
                _reference_name_update,
                inputs=[crypto_global_reference_type],
                outputs=[crypto_global_reference_name],
            )
            crypto_enabled_reference_type.input(
                _reference_name_update,
                inputs=[crypto_enabled_reference_type],
                outputs=[crypto_enabled_reference_name],
            )
            crypto_key_reference_type.input(
                _key_reference_name_updates,
                inputs=[crypto_key_reference_type],
                outputs=[
                    crypto_peer_public_key_name,
                    crypto_self_private_key_name,
                    crypto_static_symmetric_key_name,
                ],
            )
            communication_entry_type.input(
                _communication_entry_updates,
                inputs=[
                    communication_entry_type,
                    communication_entry_type_custom,
                ],
                outputs=[
                    communication_routing,
                    communication_http_group,
                    communication_socket_group,
                ],
            )
            communication_entry_type_custom.input(
                _communication_entry_updates,
                inputs=[
                    communication_entry_type,
                    communication_entry_type_custom,
                ],
                outputs=[
                    communication_routing,
                    communication_http_group,
                    communication_socket_group,
                ],
            )
            communication_entry_type.input(
                _communication_routing_guidance,
                inputs=[
                    unified_document,
                    unified_ir_state,
                    communication_entry_type,
                ],
                outputs=[communication_routing_guidance],
            )
            communication_framing.input(
                _socket_framing_updates,
                inputs=[communication_framing, communication_framing_custom],
                outputs=[
                    socket_length_group,
                    socket_delimiter_group,
                    socket_fixed_group,
                ],
            )
            communication_framing_custom.input(
                _socket_framing_updates,
                inputs=[communication_framing, communication_framing_custom],
                outputs=[
                    socket_length_group,
                    socket_delimiter_group,
                    socket_fixed_group,
                ],
            )
            code_scope.input(
                _code_scope_update,
                inputs=[code_scope, code_scope_custom],
                outputs=[code_transactions],
            )
            code_scope_custom.input(
                _code_scope_update,
                inputs=[code_scope, code_scope_custom],
                outputs=[code_transactions],
            )
            code_target_event = code_target.input(
                _code_table_form_updates,
                inputs=[unified_ir_state, code_target],
                outputs=[
                    code_set_id,
                    code_dimension_name,
                    code_dimension_description,
                    code_role,
                    code_scope,
                    code_transactions,
                    code_values,
                ],
            )
            code_target_event.then(
                _render_current_code_evidence,
                inputs=[unified_document, unified_ir_state, code_target],
                outputs=[code_confirmation_evidence],
            )
            field_target_type.input(
                _field_target_type_update,
                inputs=[field_target_type, field_target_type_custom],
                outputs=[field_item_type],
            )
            field_target_type_custom.input(
                _field_target_type_update,
                inputs=[field_target_type, field_target_type_custom],
                outputs=[field_item_type],
            )
            field_form_outputs = [
                field_name,
                field_description,
                field_document_type,
                field_target_type,
                field_required,
                field_length,
                field_precision,
                field_scale,
                field_item_type,
                field_note,
                field_code_dimension,
                field_format_hint,
                field_create_empty,
            ]
            for field_trigger in (field_transaction, field_direction):
                field_update_event = field_trigger.input(
                    _field_form_updates,
                    inputs=[
                        unified_ir_state,
                        field_transaction,
                        field_direction,
                    ],
                    outputs=field_form_outputs,
                )
                field_update_event.then(
                    _render_current_field_evidence,
                    inputs=[
                        unified_document,
                        unified_ir_state,
                        field_transaction,
                        field_direction,
                        field_name,
                    ],
                    outputs=[field_confirmation_evidence],
                )
            field_name.input(
                _render_current_field_evidence,
                inputs=[
                    unified_document,
                    unified_ir_state,
                    field_transaction,
                    field_direction,
                    field_name,
                ],
                outputs=[field_confirmation_evidence],
            )

            unified_continue_event = unified_continue_button.click(
                _continue_unified_workflow,
                inputs=[
                    unified_session,
                    unified_ir_state,
                    unified_pending_state,
                ],
                outputs=[
                    unified_status,
                    unified_result_panel,
                    unified_generated_files,
                    unified_validation_summary,
                    unified_validation_checks,
                    unified_project_path,
                    unified_project_download,
                    unified_workflow_report,
                    unified_validation_report,
                    unified_validation_diagnostics,
                    unified_progress,
                    unified_generated_files_summary,
                    unified_key_generated_files,
                    unified_validation_diagnostics_panel,
                    unified_generated_files_panel,
                ],
            )
            _scroll_after(unified_continue_event, "unified-result-panel")

        build_project_distiller_tab(PROJECT_ROOT)

        # 旧页面仅保留供内部复用，不注册到单入口主页。
        def _build_legacy_mapping_ui() -> None:
            with gr.Row():
                load_sx = gr.Button("载入授信真实数据", variant="secondary")
                load_cif = gr.Button("载入 CIF 真实数据", variant="secondary")
            with gr.Row():
                with gr.Column():
                    gr.Markdown("### 源侧码值表")
                    source_file = gr.File(label="上传 JSON", type="filepath")
                    source_text = gr.Code(
                        label="或粘贴 JSON", language="json", lines=12
                    )
                with gr.Column():
                    gr.Markdown("### 目标侧码值表")
                    target_file = gr.File(label="上传 JSON", type="filepath")
                    target_text = gr.Code(
                        label="或粘贴 JSON", language="json", lines=12
                    )
                with gr.Column():
                    gr.Markdown("### 标准答案（可选）")
                    answer_file = gr.File(label="上传标准答案", type="filepath")
                    answer_text = gr.Code(
                        label="或粘贴标准答案", language="json", lines=12
                    )
            run_button = gr.Button("开始语义对齐", variant="primary")
            score_summary = gr.Markdown()
            alignment_table = gr.Dataframe(
                headers=ALIGNMENT_HEADERS,
                datatype=["str", "str", "str", "number", "str"],
                label="AI 对齐结果",
                interactive=False,
                wrap=True,
            )
            detail_table = gr.Dataframe(
                headers=DETAIL_HEADERS,
                datatype=["str", "str", "str", "str", "str"],
                label="配错与漏配明细",
                interactive=False,
                wrap=True,
            )
            result_json = gr.Code(
                label="完整 ai_result.json（可复制）", language="json"
            )
            result_download = gr.File(label="下载 ai_result.json")

            gr.Markdown("### Java 枚举代码")
            with gr.Row():
                enum_class_name = gr.Textbox(
                    label="Java 枚举类名", value="CertificateTypeMapping"
                )
                enum_constant_prefix = gr.Textbox(
                    label="枚举名（常量前缀）", value="CERT_TYPE"
                )
                enum_threshold = gr.Slider(
                    minimum=0,
                    maximum=1,
                    value=0.8,
                    step=0.05,
                    label="置信度阈值",
                )
            enum_button = gr.Button("生成 Java 枚举代码", variant="secondary")
            enum_summary = gr.Markdown()
            enum_code = gr.Code(label="Java 枚举代码（可复制）", language=None)

            load_sx.click(
                lambda: _sample_texts("授信"),
                outputs=[source_text, target_text, answer_text],
            )
            load_cif.click(
                lambda: _sample_texts("CIF"),
                outputs=[source_text, target_text, answer_text],
            )
            run_button.click(
                _run_mapping,
                inputs=[
                    source_file,
                    source_text,
                    target_file,
                    target_text,
                    answer_file,
                    answer_text,
                ],
                outputs=[
                    alignment_table,
                    score_summary,
                    detail_table,
                    result_json,
                    result_download,
                ],
            )
            enum_button.click(
                _generate_java_enum,
                inputs=[
                    result_json,
                    enum_class_name,
                    enum_constant_prefix,
                    enum_threshold,
                ],
                outputs=[enum_summary, enum_code],
            )

        def _build_legacy_experiment_ui() -> None:
            with gr.Row():
                result_file = gr.File(label="上传 ai_result.json", type="filepath")
                result_text = gr.Code(label="或粘贴 AI 结果", language="json", lines=10)
            with gr.Row():
                target_system = gr.Dropdown(
                    choices=["授信", "CIF"], value="授信", label="标准答案类型"
                )
                experiment_answer_file = gr.File(
                    label="上传标准答案（可选）", type="filepath"
                )
                experiment_answer_text = gr.Code(
                    label="或粘贴标准答案（可选）", language="json", lines=8
                )
            experiment_button = gr.Button("加载并验证", variant="primary")
            experiment_summary = gr.Markdown()
            experiment_table = gr.Dataframe(
                headers=ALIGNMENT_HEADERS,
                datatype=["str", "str", "str", "number", "str"],
                label="已有实验结果与 AI 理由",
                interactive=False,
                wrap=True,
            )
            experiment_details = gr.Dataframe(
                headers=DETAIL_HEADERS,
                datatype=["str", "str", "str", "str", "str"],
                label="配错与漏配明细",
                interactive=False,
                wrap=True,
            )
            experiment_json = gr.Code(label="完整实验结果（可复制）", language="json")
            experiment_button.click(
                _run_experiment,
                inputs=[
                    result_file,
                    result_text,
                    experiment_answer_file,
                    experiment_answer_text,
                    target_system,
                ],
                outputs=[
                    experiment_table,
                    experiment_summary,
                    experiment_details,
                    experiment_json,
                ],
            )

        def _build_legacy_dto_ui() -> None:
            document_file = gr.File(
                label="上传 DOCX 接口文档",
                file_types=[".docx"] + ([".pdf"] if pdf_entry_enabled() else []),
                type="filepath",
            )
            parse_document_button = gr.Button("识别文档表格", variant="secondary")
            document_summary = gr.Markdown()
            document_tables = gr.Dataframe(
                headers=DOCUMENT_TABLE_HEADERS,
                datatype=["number", "str", "str", "number", "number"],
                label="已识别的字段定义表和码值表",
                interactive=False,
                wrap=True,
            )
            with gr.Row():
                field_table = gr.Dropdown(
                    choices=[],
                    label="选择字段定义表",
                )
                dto_class_name = gr.Textbox(
                    label="Java DTO 类名", value="Zjsz001RequestDto"
                )
            generate_dto_button = gr.Button("生成 Java DTO", variant="primary")
            dto_summary = gr.Markdown()
            with gr.Row():
                extracted_fields = gr.Code(
                    label="抽取的字段 JSON", language="json", lines=20
                )
                dto_code = gr.Code(
                    label="Java DTO 代码（可复制）", language=None, lines=20
                )
            validation_summary = gr.Markdown()
            unmatched_fields = gr.Code(
                label="样例中未匹配的字段", language="json", lines=8
            )

            parse_document_button.click(
                _parse_docx_upload,
                inputs=[document_file],
                outputs=[document_tables, field_table, document_summary],
            )
            generate_dto_button.click(
                _generate_java_dto,
                inputs=[document_file, field_table, dto_class_name],
                outputs=[
                    dto_summary,
                    extracted_fields,
                    dto_code,
                    validation_summary,
                    unmatched_fields,
                ],
            )

    return demo


if __name__ == "__main__":
    load_project_env()
    configure_logging()
    get_llm_settings()
    LOGGER.info("Gradio 调试界面启动")
    build_app().queue().launch()
