from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import gradio as gr

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import generate_dto_from_document, load_json_data, parse_docx
from ir_agent.workflow import WorkflowServices, start_agent_workflow_session
from webapp.app import (
    _WORKFLOW_SESSIONS,
    APP_CSS,
    _apply_code_confirmation_form,
    _apply_communication_confirmation_form,
    _apply_crypto_confirmation_form,
    _apply_field_confirmation_form,
    _apply_transaction_confirmation_form,
    _code_preview_rows,
    _code_scope_update,
    _communication_entry_updates,
    _communication_routing_guidance,
    _confirm_code_guidance,
    _confirm_communication_guidance,
    _confirm_crypto_guidance,
    _confirm_field_guidance,
    _confirm_integration_for_web,
    _confirm_transaction_guidance,
    _consistency_finding_rows,
    _consistency_review_summary,
    _continue_unified_workflow,
    _crypto_deployment_updates,
    _crypto_scheme_updates,
    _delete_integration_placement,
    _discard_workflow_session,
    _document_confirmed_decision_updates,
    _export_ir_confirmation,
    _extraction_preview_updates,
    _extraction_status,
    _field_preview_rows,
    _field_target_type_update,
    _generate_java_dto,
    _generate_java_enum,
    _initialize_confirmation_forms,
    _load_ir_confirmation,
    _parse_docx_upload,
    _prepare_code_confirmation_preview,
    _prepare_communication_confirmation_preview,
    _prepare_crypto_confirmation_preview,
    _prepare_field_confirmation_preview,
    _prepare_transaction_confirmation_preview,
    _render_current_code_evidence,
    _render_current_field_evidence,
    _reset_integration_archive_state,
    _run_experiment,
    _run_integration_distillation,
    _run_unified_extraction,
    _sample_texts,
    _select_integration_placement,
    _socket_framing_updates,
    _store_workflow_session,
    _task_mode_updates,
    _validation_diagnostic_rows,
    _validation_rows,
    _workflow_progress,
    _workflow_progress_bar,
    build_app,
)
from webapp.integration_mode import PlacementValidationError


class WebAppTests(unittest.TestCase):
    def tearDown(self) -> None:
        _WORKFLOW_SESSIONS.clear()

    def test_real_sample_buttons_return_expected_datasets(self):
        expected_counts = {"授信": (15, 18, 18), "CIF": (15, 13, 16)}
        for system, counts in expected_counts.items():
            with self.subTest(system=system):
                values = [json.loads(value) for value in _sample_texts(system)]
                self.assertEqual(counts, tuple(len(value) for value in values))

    def test_experiment_callback_renders_accuracy_details_and_reasons(self):
        source = load_json_data(ROOT / "request_zjlx.json")
        answers = load_json_data(ROOT / "answer_sxzjlx.json")
        expected = {item["desc"]: item["sxcode"] for item in answers}
        source = [item for item in source if item["name"] in expected]
        results = [
            {
                "src_code": item["code"],
                "src_name": item["name"],
                "matched_code": expected[item["name"]],
                "confidence": 0.91,
                "reason": "网页回调验证：名称语义对应",
            }
            for item in source
        ]
        results[0]["matched_code"] = "wrong"
        results[1]["matched_code"] = None
        artifact = {
            "schema_version": 1,
            "status": "ok",
            "source_items": source,
            "results": results,
        }

        table, summary, details, rendered = _run_experiment(
            None,
            json.dumps(artifact, ensure_ascii=False),
            None,
            json.dumps(answers, ensure_ascii=False),
            "授信",
        )

        self.assertEqual(len(source), len(table))
        self.assertIn(f"准确率：{(len(source) - 2) / len(source):.2%}", summary)
        self.assertEqual({"配错", "漏配"}, {row[0] for row in details})
        self.assertIn("网页回调验证：名称语义对应", rendered)

    def test_app_exposes_agent_and_project_distiller_as_top_level_tabs(self):
        app = build_app()
        self.assertEqual("AI驱动接口智能适配系统", app.title)
        labels = [
            block.label
            for block in app.blocks.values()
            if getattr(block, "label", None)
        ]
        top_level_tabs = [
            block
            for block in app.blocks.values()
            if isinstance(block, gr.Tab)
            and isinstance(getattr(block, "parent", None), gr.Tabs)
            and isinstance(getattr(block.parent, "parent", None), gr.Blocks)
        ]
        self.assertEqual(
            ["接口智能适配 Agent", "项目骨架蒸馏"],
            [block.label for block in top_level_tabs],
        )
        for legacy_label in ("码值映射对齐", "实验验证", "实体类生成"):
            self.assertNotIn(legacy_label, labels)
        self.assertNotIn("IR 人工确认", labels)
        self.assertIn("上传接口文档", labels)
        self.assertIn("本次任务", labels)
        self.assertIn("上传已有 Java 工程 ZIP", labels)
        self.assertIn("七层骨架与生成位置建议（可编辑模块和包名）", labels)
        self.assertIn("下载候选骨架模板", labels)
        self.assertNotIn("下载生成蓝图", labels)
        self.assertNotIn("下载已确认骨架模板", labels)
        self.assertIn("生成的工程文件", labels)
        self.assertIn("验证报告摘要", labels)
        self.assertIn("javac 编译器详细错误", labels)
        archive_block = next(
            block
            for block in app.blocks.values()
            if getattr(block, "label", None) == "上传已有 Java 工程 ZIP"
        )
        document_block = next(
            block
            for block in app.blocks.values()
            if getattr(block, "label", None) == "上传接口文档"
        )
        archive_change_dependencies = [
            dependency
            for dependency in app.config["dependencies"]
            if (archive_block._id, "change") in dependency.get("targets", [])
        ]
        self.assertEqual(1, len(archive_change_dependencies))
        self.assertIn(
            document_block._id,
            archive_change_dependencies[0]["outputs"],
        )
        self.assertIn("入口类型", labels)
        self.assertIn("加密方案", labels)
        self.assertIn("码表角色", labels)
        self.assertIn("提取的交易列表", labels)
        self.assertIn("按交易筛选字段", labels)
        self.assertIn("提取的字段列表", labels)
        self.assertIn("按维度筛选码值", labels)
        self.assertIn("提取的码值列表", labels)
        self.assertIn("协议一致性问题", labels)
        rendered_config = repr(app.config)
        self.assertIn("AI驱动接口智能适配系统", rendered_config)
        self.assertIn("详细字段与码值列表", rendered_config)
        self.assertIn("使用默认骨架生成新工程", rendered_config)
        self.assertIn("基于已有 Java 工程新增接口", rendered_config)
        self.assertIn("理解工程骨架", rendered_config)
        self.assertIn("确认骨架与生成位置", rendered_config)
        self.assertIn("按接口方法名逐一路由", rendered_config)
        self.assertIn("由管理器统一分发", rendered_config)
        self.assertIn("决定中文如何转换为字节", rendered_config)
        self.assertIn("会在生成时替换为具体交易码", rendered_config)
        self.assertIn("JSON、XML 还是普通文本", rendered_config)
        self.assertIn("删除选中行", rendered_config)
        self.assertIn("LAYER_ANCHOR_*", rendered_config)
        self.assertNotIn("当前项修正 JSON", rendered_config)
        self.assertNotIn("应用当前项修正", rendered_config)
        self.assertNotIn('"label": "IR 预览"', rendered_config)
        self.assertIn("查看原始 IR（JSON）", rendered_config)
        self.assertEqual(5, rendered_config.count("生成确认预览"))
        self.assertEqual(5, rendered_config.count("确认并写入 IR"))
        for old_apply_button in (
            "应用交易入口确认",
            "应用字段确认",
            "应用码表确认",
            "应用加密确认",
            "应用通讯确认",
        ):
            self.assertNotIn(old_apply_button, rendered_config)
        self.assertIn("上传 Java 项目源码 ZIP", labels)
        self.assertIn("分类结果", labels)
        self.assertIn("AI 初步判断", rendered_config)
        self.assertIn("规则核验判断", rendered_config)
        self.assertIn("交叉核验状态", rendered_config)
        self.assertIn("project-distiller-ai-reading", rendered_config)
        for evidence_id in (
            "confirmation-evidence-transactions",
            "confirmation-evidence-field-tables",
            "confirmation-evidence-code-tables",
            "confirmation-evidence-cryptography",
            "confirmation-evidence-communications",
        ):
            self.assertIn(evidence_id, rendered_config)

        accordions = {
            block.label: block
            for block in app.blocks.values()
            if isinstance(block, gr.Accordion)
        }
        for collapsed_label in (
            "详细字段与码值列表",
            "点击查看协议一致性核查详情",
            "查看原始 IR（JSON）",
            "点击查看待人工确认清单",
            "点击查看全部生成文件路径",
        ):
            with self.subTest(accordion=collapsed_label):
                self.assertIn(collapsed_label, accordions)
                self.assertFalse(accordions[collapsed_label].open)
        diagnostics = accordions["javac 编译器详细错误（验证未通过）"]
        self.assertFalse(diagnostics.visible)
        self.assertFalse(diagnostics.open)
        evidence_accordions = [
            block
            for block in app.blocks.values()
            if isinstance(block, gr.Accordion)
            and block.label == "查看AI找到的文档依据"
        ]
        self.assertEqual(5, len(evidence_accordions))
        self.assertTrue(all(not block.open for block in evidence_accordions))
        self.assertTrue(
            all(
                "fixed-scroll-accordion" in (block.elem_classes or [])
                for block in accordions.values()
            )
        )
        single_table_accordions = (
            "点击查看协议一致性核查详情",
            "点击查看待人工确认清单",
            "javac 编译器详细错误（验证未通过）",
            "点击查看全部生成文件路径",
        )
        for label in single_table_accordions:
            with self.subTest(single_table_accordion=label):
                self.assertIn(
                    "single-table-scroll-accordion",
                    accordions[label].elem_classes,
                )
        extraction_details = accordions["详细字段与码值列表"]
        self.assertIn(
            "extraction-details-scroll-accordion",
            extraction_details.elem_classes,
        )

        placement_table = next(
            block
            for block in app.blocks.values()
            if getattr(block, "label", None)
            == "七层骨架与生成位置建议（可编辑模块和包名）"
        )
        self.assertEqual((4, "fixed"), placement_table.col_count)

        custom_input_ids = (
            "transaction-entry-custom",
            "crypto-scheme-custom",
            "crypto-mode-custom",
            "communication-entry-custom",
            "communication-format-custom",
            "communication-routing-custom",
            "communication-framing-custom",
        )
        components_by_id = {
            block.elem_id: block
            for block in app.blocks.values()
            if getattr(block, "elem_id", None)
        }
        self.assertIn("extraction-details-accordion", components_by_id)
        self.assertIsInstance(
            components_by_id["extraction-details-accordion"], gr.Accordion
        )
        preview_heights = {
            "提取的交易列表": 220,
            "提取的字段列表": 420,
            "提取的码值列表": 420,
        }
        for label, expected_height in preview_heights.items():
            table = next(
                block
                for block in app.blocks.values()
                if getattr(block, "label", None) == label
            )
            self.assertEqual(expected_height, table.height)
            self.assertIn("fixed-preview-table", table.elem_classes)
        validation_table = components_by_id["validation-gates-table"]
        self.assertEqual(
            ["验证项", "这项在确认什么", "结果", "问题数", "失败摘要"],
            validation_table.headers,
        )
        self.assertEqual(["str", "str", "str", "number", "str"], validation_table.datatype)
        for table_label in (
            "协议一致性问题",
            "待人工确认清单",
            "javac 编译器详细错误",
        ):
            table = next(
                block
                for block in app.blocks.values()
                if getattr(block, "label", None) == table_label
            )
            self.assertEqual(260, table.height)
        generated_files = next(
            block
            for block in app.blocks.values()
            if getattr(block, "label", None) == "生成的工程文件"
        )
        self.assertEqual(520, generated_files.height)
        self.assertIn(
            "generated-files-scroll-accordion",
            accordions["点击查看全部生成文件路径"].elem_classes,
        )
        for elem_id in custom_input_ids:
            with self.subTest(custom_input=elem_id):
                self.assertIn(elem_id, components_by_id)
                component = components_by_id[elem_id]
                self.assertIsInstance(component, gr.Textbox)
                self.assertIs(component.interactive, True)

    def test_integration_placement_row_can_be_selected_and_deleted(self):
        selected, message = _select_integration_placement(
            SimpleNamespace(index=(1, 2))
        )
        self.assertEqual(1, selected)
        self.assertIn("第 2 行", message)

        rows = [
            ["LAYER_ANCHOR_ENTRY", "entry", "impl", "com.example.controller"],
            ["LAYER_ANCHOR_DB", "db", "db", "com.example.db"],
        ]
        update, selected, message = _delete_integration_placement(rows, selected)

        self.assertIsNone(selected)
        self.assertEqual([rows[0]], update["value"])
        self.assertIn("LAYER_ANCHOR_DB", message)

    def test_confirmation_actions_scroll_to_stable_workflow_targets(self):
        app = build_app()
        target_ids = {
            "integration-confirmed-anchor",
            "unified-document-upload",
            "transaction-confirmation-group",
            "transaction-guidance-questions",
            "transaction-guidance-review",
            "field-confirmation-group",
            "field-guidance-questions",
            "field-guidance-review",
            "code-confirmation-group",
            "code-guidance-questions",
            "code-guidance-review",
            "crypto-confirmation-group",
            "crypto-guidance-questions",
            "crypto-guidance-review",
            "communication-confirmation-group",
            "communication-guidance-questions",
            "communication-guidance-review",
            "unified-continue-action",
            "unified-result-panel",
        }
        component_ids = [
            block.elem_id
            for block in app.blocks.values()
            if getattr(block, "elem_id", None)
        ]
        for target_id in target_ids:
            with self.subTest(target_id=target_id):
                self.assertEqual(1, component_ids.count(target_id))

        dependencies = app.config["dependencies"]
        scroll_dependencies = [
            dependency
            for dependency in dependencies
            if dependency.get("js")
            and "requestAnimationFrame" in dependency["js"]
        ]
        self.assertEqual(17, len(scroll_dependencies))
        for dependency in scroll_dependencies:
            self.assertFalse(dependency["backend_fn"])
            self.assertFalse(dependency["scroll_to_output"])
            self.assertIsNotNone(dependency["trigger_after"])
            self.assertIn("prefers-reduced-motion", dependency["js"])
            self.assertIn("workflow-progress", dependency["js"])

        post_confirmation_scrolls = [
            dependency
            for dependency in scroll_dependencies
            if "transaction-confirmation-group" in dependency["js"]
            and "unified-continue-action" in dependency["js"]
        ]
        self.assertEqual(5, len(post_confirmation_scrolls))
        dependencies_by_id = {
            dependency["id"]: dependency for dependency in dependencies
        }
        for dependency in post_confirmation_scrolls:
            preview_refresh = dependencies_by_id[dependency["trigger_after"]]
            confirmation_refresh = dependencies_by_id[
                preview_refresh["trigger_after"]
            ]
            self.assertTrue(preview_refresh["backend_fn"])
            self.assertTrue(confirmation_refresh["backend_fn"])
            self.assertIsNotNone(confirmation_refresh["trigger_after"])

    def test_enterprise_theme_keeps_tables_and_primary_actions_distinct(self):
        for declaration in (
            "--body-background-fill: #f3f2f2",
            "--button-primary-background-fill: #e60012",
            "--button-primary-background-fill-hover: #c7000b",
            "--body-text-color: #2c2a29",
            "--body-text-color-subdued: #666464",
            "--table-even-background-fill: #f7f6f6",
            "--table-row-focus: #fff0f1",
            "@keyframes enterprise-loader-spin",
            'svg[viewBox="-1200 -1200 3000 3000"]',
            "border-top-color: #e60012",
            "border-right-color: #9b0000",
            ".confirmation-workbench",
            ".primary-cta",
            'button[role="tab"][aria-selected="true"]',
            '.table-wrap[role="grid"] table',
            "overscroll-behavior-x: contain",
            "overscroll-behavior-y: auto",
            ".fixed-scroll-accordion > button.label-wrap + div",
            "height: min(320px, 52vh) !important",
            "overflow-y: auto !important",
            "scrollbar-gutter: stable",
            ".single-table-scroll-accordion > button.label-wrap + div",
            '.single-table-scroll-accordion .table-wrap[role="grid"]',
            "height: 260px !important",
            ".extraction-details-scroll-accordion > button.label-wrap + div",
            "height: min(680px, 76vh) !important",
            ".fixed-preview-table .table-wrap[role=\"grid\"]",
            "resize: none !important",
            ".preview-table-compact .table-wrap[role=\"grid\"]",
            "height: 220px !important",
            ".preview-table-standard .table-wrap[role=\"grid\"]",
            "height: 420px !important",
            'svelte-virtual-table-viewport > table.table',
            "overflow-anchor: none",
            "table.table > thead > tr > th",
            "position: sticky !important",
            "background-clip: padding-box",
            "transform: none !important",
            ".generated-files-scroll-accordion",
            "height: min(520px, 64vh) !important",
            "#validation-gates-table td:nth-child(2)",
            'input[type="checkbox"]:checked',
            '[data-testid="checkbox-group"] label.selected',
            'input[type="radio"]:checked',
            'label.selected:has(input[type="radio"])',
            ".toast-body.error",
        ):
            self.assertIn(declaration, APP_CSS)
        self.assertNotIn(".gradio-container input,", APP_CSS)
        self.assertNotIn("linear-gradient", APP_CSS)
        self.assertNotIn("radial-gradient", APP_CSS)
        self.assertNotIn("transform: translateZ(0)", APP_CSS)

        app = build_app()
        components_by_id = {
            block.elem_id: block
            for block in app.blocks.values()
            if getattr(block, "elem_id", None)
        }
        continue_action = components_by_id["unified-continue-action"]
        self.assertIn("primary-cta", continue_action.elem_classes)
        for group_id in (
            "transaction-confirmation-group",
            "field-confirmation-group",
            "code-confirmation-group",
            "crypto-confirmation-group",
            "communication-confirmation-group",
        ):
            self.assertIn(
                "confirmation-workbench",
                components_by_id[group_id].elem_classes,
            )
        self.assertEqual(520, components_by_id["integration-placement-table"].height)

    def test_integration_distillation_relays_staged_progress(self):
        progress_updates = []

        def fake_analysis(_archive, *, output_root, progress_callback):
            self.assertTrue(str(output_root).endswith("generated/integrated-runs"))
            progress_callback(0.10, "正在提取文件级依赖图（1/2）")
            progress_callback(0.55, "正在 AI 逐类分析（第 1 批/共 4 批）")
            progress_callback(0.89, "正在生成专业骨架解读报告")
            return "context", "status", "interpretation", [["role"]], "/tmp/template.json"

        def record_progress(value, desc=None, **_kwargs):
            progress_updates.append((value, desc))

        with patch("webapp.app.analyze_integration_archive", side_effect=fake_analysis):
            result = _run_integration_distillation(
                "/tmp/project.zip",
                progress=record_progress,
            )

        self.assertEqual("context", result[0])
        self.assertEqual(
            [0.01, 0.10, 0.55, 0.89, 1],
            [value for value, _description in progress_updates],
        )
        self.assertIn("第 1 批/共 4 批", progress_updates[2][1])

    def test_empty_transaction_selection_is_clear_and_persistent(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )

        with self.assertRaises(gr.Error) as raised:
            _prepare_transaction_confirmation_preview(
                artifact["partialIr"],
                artifact["pendingConfirmations"],
                [],
                "HTTP",
                "",
            )

        self.assertIsNone(raised.exception.duration)
        self.assertIn("请至少选择 1 项", raised.exception.message)
        self.assertIn("这次入口确认适用于哪些交易", raised.exception.message)
        self.assertNotIn("selectedTransactions", raised.exception.message)

    def test_final_confirmation_form_errors_are_persistent(self):
        invalid_cases = (
            (_apply_transaction_confirmation_form, ({}, [], [], "HTTP")),
            (
                _apply_crypto_confirmation_form,
                (
                    {},
                    [],
                    [],
                    "CONFIG_ITEM",
                    "crypto.enabled",
                    "NONE",
                    "CONFIG_ITEM",
                    "crypto.enabled",
                    "ECB",
                    "BASE64",
                    "CONFIG_ITEM",
                    "peerPublicKey",
                    "selfPrivateKey",
                    "staticSymmetricKey",
                    16,
                ),
            ),
            (
                _apply_communication_confirmation_form,
                (
                    {},
                    [],
                    [],
                    "HTTP",
                    "JSON",
                    "UTF-8",
                    "PATH",
                    "/api/{transactionCode}",
                    "application/json",
                    "NONE",
                    "transactionCode",
                    None,
                    "",
                    None,
                ),
            ),
        )

        for callback, arguments in invalid_cases:
            with self.subTest(callback=callback.__name__):
                with self.assertRaises(gr.Error) as raised:
                    callback(*arguments)
                self.assertIsNone(raised.exception.duration)

    def test_integration_confirmation_lists_every_placement_problem(self):
        problems = PlacementValidationError(
            [
                "缺少 adaptation 层的生成位置核对行",
                "缺少 db 层的生成位置核对行",
            ]
        )
        with patch(
            "webapp.app.confirm_integration_placements", side_effect=problems
        ):
            status, context_id, document, unified_status, anchor = (
                _confirm_integration_for_web("context", [])
            )

        self.assertEqual("context", context_id)
        self.assertIn("共发现 2 项问题", status)
        self.assertIn("adaptation 层", status)
        self.assertIn("db 层", status)
        self.assertEqual(status, unified_status)
        self.assertIsNone(document["value"])
        self.assertFalse(document["interactive"])
        self.assertFalse(anchor["visible"])

    def test_new_integration_archive_invalidates_old_project_workflow(self):
        _WORKFLOW_SESSIONS["old-project-session"] = object()

        updates = _reset_integration_archive_state(
            "/tmp/project-b.zip", "old-project-session"
        )

        self.assertEqual(18, len(updates))
        self.assertEqual("", updates[0])
        self.assertIn("已选择新的 Java 工程", updates[1])
        self.assertEqual([], updates[3]["value"])
        self.assertFalse(updates[3]["interactive"])
        self.assertIsNone(updates[4])
        self.assertEqual("", updates[5])
        self.assertFalse(updates[7]["interactive"])
        self.assertIsNone(updates[8]["value"])
        self.assertFalse(updates[8]["interactive"])
        self.assertEqual("", updates[9])
        self.assertEqual([], updates[10])
        self.assertEqual({}, updates[11])
        self.assertFalse(updates[12]["visible"])
        self.assertFalse(updates[13]["visible"])
        self.assertFalse(updates[14]["interactive"])
        self.assertIn("新骨架确认后", updates[15])
        self.assertFalse(updates[17]["visible"])
        self.assertNotIn("old-project-session", _WORKFLOW_SESSIONS)

    def test_task_mode_switch_invalidates_old_workflow(self):
        for mode, extending in (
            ("使用默认骨架生成新工程", False),
            ("基于已有 Java 工程新增接口", True),
        ):
            with self.subTest(mode=mode):
                session_id = f"session-{extending}"
                _WORKFLOW_SESSIONS[session_id] = object()

                updates = _task_mode_updates(mode, session_id)

                self.assertEqual(20, len(updates))
                self.assertEqual(extending, updates[0]["visible"])
                self.assertIsNone(updates[1]["value"])
                self.assertEqual("", updates[2])
                self.assertIsNone(updates[10]["value"])
                self.assertEqual(not extending, updates[10]["interactive"])
                self.assertEqual("", updates[11])
                self.assertFalse(updates[14]["visible"])
                self.assertFalse(updates[15]["visible"])
                self.assertFalse(updates[16]["interactive"])
                self.assertFalse(updates[19]["visible"])
                self.assertNotIn(session_id, _WORKFLOW_SESSIONS)

    def test_real_document_only_auto_confirms_explicit_uniform_decisions(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )

        updates = _document_confirmed_decision_updates(
            str(ROOT / "公积金冲还商业贷款接口文档(4).docx"),
            artifact["partialIr"],
            artifact["pendingConfirmations"],
        )

        self.assertEqual(12, len(updates))

        transaction_status, transaction_question, transaction_choice = updates[:3]
        self.assertFalse(transaction_status["visible"])
        self.assertTrue(transaction_question["visible"])
        self.assertTrue(transaction_choice["interactive"])
        self.assertNotIn("value", transaction_choice)

        crypto_status, crypto_question, crypto_choice = updates[3:6]
        self.assertTrue(crypto_status["visible"])
        self.assertIn("已从文档确认，无需选择：分组模式 = ECB", crypto_status["value"])
        self.assertFalse(crypto_question["visible"])
        self.assertEqual("ECB", crypto_choice["value"])
        self.assertFalse(crypto_choice["interactive"])

        communication_status, communication_question, communication_choice = updates[6:9]
        self.assertFalse(communication_status["visible"])
        self.assertTrue(communication_question["visible"])
        self.assertTrue(communication_choice["interactive"])
        self.assertNotIn("value", communication_choice)

        format_status, format_question, format_choice = updates[9:12]
        self.assertTrue(format_status["visible"])
        self.assertIn("已从文档确认，无需选择：报文格式 = JSON", format_status["value"])
        self.assertFalse(format_question["visible"])
        self.assertEqual("JSON", format_choice["value"])
        self.assertFalse(format_choice["interactive"])

    def test_extraction_preview_defaults_and_filters_real_four_transaction_ir(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = artifact["partialIr"]

        (
            transaction_rows,
            transaction_filter,
            field_rows,
            dimension_filter,
            code_rows,
        ) = _extraction_preview_updates(partial_ir)

        self.assertEqual(4, len(transaction_rows))
        self.assertEqual(
            {"ZJSZ001", "ZJSZ002", "ZJSZ003", "ZJSZ004"},
            {row[0] for row in transaction_rows},
        )
        self.assertTrue(all(row[2] == "待确认" for row in transaction_rows))
        self.assertEqual("__ALL__", transaction_filter["value"])
        self.assertEqual(
            [
                ("全部交易", "__ALL__"),
                "ZJSZ001",
                "ZJSZ002",
                "ZJSZ003",
                "ZJSZ004",
            ],
            transaction_filter["choices"],
        )
        self.assertEqual(126, len(field_rows))

        zjsz002_rows = _field_preview_rows(partial_ir, "ZJSZ002")
        self.assertEqual(45, len(zjsz002_rows))
        self.assertEqual({"ZJSZ002"}, {row[0] for row in zjsz002_rows})
        self.assertEqual(39, sum(row[1] == "请求" for row in zjsz002_rows))
        self.assertEqual(6, sum(row[1] == "应答" for row in zjsz002_rows))

        self.assertEqual("__ALL__", dimension_filter["value"])
        self.assertEqual(
            [
                ("全部维度", "__ALL__"),
                "DIMENSION_5_1",
                "DIMENSION_5_2",
                "DIMENSION_5_3",
                "DIMENSION_5_4",
            ],
            dimension_filter["choices"],
        )
        self.assertEqual(147, len(code_rows))

        dimension_5_2_rows = _code_preview_rows(partial_ir, "DIMENSION_5_2")
        self.assertEqual(31, len(dimension_5_2_rows))
        self.assertEqual({"DIMENSION_5_2"}, {row[0] for row in dimension_5_2_rows})
        self.assertEqual({"SOURCE_5_2"}, {row[1] for row in dimension_5_2_rows})

    def test_consistency_findings_render_as_readable_rows(self):
        rows = _consistency_finding_rows(
            [
                {
                    "transactionCode": "ZJSZ001",
                    "direction": "request",
                    "jsonPath": "$.DATA.ZJLX",
                    "message": "样例值不在码值维度中",
                    "declaredValue": {"allowedCodes": ["01", "02"]},
                    "actualValue": "99",
                    "sourceLocation": ["DOCX 段落 12", "DOCX 段落 47"],
                    "severity": "ERROR",
                    "status": "待处理",
                }
            ]
        )

        self.assertEqual(1, len(rows))
        self.assertEqual(9, len(rows[0]))
        self.assertEqual("ZJSZ001", rows[0][0])
        self.assertEqual("请求", rows[0][1])
        self.assertIn("样例值不在码值维度中", rows[0][3])
        self.assertIn('"allowedCodes": ["01", "02"]', rows[0][4])
        self.assertEqual("DOCX 段落 12\nDOCX 段落 47", rows[0][6])
        self.assertEqual("错误", rows[0][7])

    def test_consistency_summary_explains_scope_and_result_impact(self):
        clean = _consistency_review_summary([])
        self.assertIn("人工逐条比对", clean)
        self.assertIn("未发现", clean)
        self.assertIn("不代表文档质量完全没有问题", clean)

        risky = _consistency_review_summary(
            [
                ["TX_A", "请求", "$.code", "矛盾", "01", "99", "第 3 节", "错误", "待处理"],
                ["TX_A", "响应", "$.name", "不一致", "必填", "缺失", "第 4 节", "警告", "待处理"],
            ]
        )
        self.assertIn("发现 2 处", risky)
        self.assertIn("错误 1 处", risky)
        self.assertIn("警告 1 处", risky)
        self.assertIn("降低相关生成结果的可信度", risky)

    def test_routing_guidance_is_explicit_and_preserves_uncertainty(self):
        evidence = SimpleNamespace(
            found=True,
            excerpts=(
                SimpleNamespace(
                    location="文档第 6 节",
                    quote="Socket 收到报文后必须根据 JYDM 交易代码分发。",
                ),
            ),
        )
        with patch(
            "webapp.app.build_confirmation_evidence",
            return_value={"communications": {"routingStrategy": evidence}},
        ):
            grounded = _communication_routing_guidance(
                "mock-document.md",
                {
                    "communications": [
                        {
                            "entryType": "SOCKET",
                            "routingStrategy": "TRANSACTION_CODE",
                        }
                    ]
                },
                "SOCKET",
            )
        self.assertIn("根据文档要求", grounded)
        self.assertIn("文档第 6 节", grounded)
        self.assertIn("JYDM", grounded)

        socket_guidance = _communication_routing_guidance(
            None,
            {
                "communications": [
                    {"entryType": "SOCKET", "routingStrategy": "TRANSACTION_CODE"}
                ]
            },
            "SOCKET",
        )
        self.assertIn("TRANSACTION_CODE", socket_guidance)
        self.assertIn("文档中未找到", socket_guidance)

        http_guidance = _communication_routing_guidance(
            None,
            {
                "communications": [
                    {"entryType": "HTTP", "routingStrategy": "METHOD_LEVEL"}
                ]
            },
            "HTTP",
        )
        self.assertIn("METHOD_LEVEL", http_guidance)
        self.assertIn("人工复核", http_guidance)

        undecided = _communication_routing_guidance(None, {}, "HTTP")
        self.assertIn("暂未形成唯一", undecided)

    def test_docx_parse_callback_lists_real_tables_without_llm(self):
        rows, dropdown_update, summary = _parse_docx_upload(
            str(ROOT / "公积金冲还商业贷款接口文档(4).docx")
        )

        self.assertEqual(12, len(rows))
        self.assertEqual("字段定义表", rows[0][1])
        self.assertEqual("码值表", rows[-1][1])
        self.assertEqual("2", dropdown_update["value"])
        self.assertEqual(8, len(dropdown_update["choices"]))
        self.assertIn("总表格 15 张", summary)

    def test_dto_callback_renders_fields_code_and_validation(self):
        document = ROOT / "公积金冲还商业贷款接口文档(4).docx"
        table = parse_docx(document).table_by_index(2)
        fake_fields = [
            {
                "name": row["字段名称"].lstrip("…"),
                "desc": row["中文描述"],
                "type": row["数据类型"],
                "required": row["是否必须"] == "M",
                "note": row["备注"],
            }
            for row in table.records()
        ]
        workflow_result = generate_dto_from_document(
            document,
            table_index=2,
            class_name="Zjsz001RequestDto",
            llm_callable=lambda _messages: fake_fields,
        )

        with patch(
            "webapp.app.generate_dto_from_document", return_value=workflow_result
        ):
            summary, fields_json, code, validation, unmatched = _generate_java_dto(
                str(document), "2", "Zjsz001RequestDto"
            )

        self.assertIn("抽取 24 个字段", summary)
        self.assertEqual(24, len(json.loads(fields_json)))
        self.assertIn("public class Zjsz001RequestDto", code)
        self.assertIn("通过率 100.00%", validation)
        self.assertEqual([], json.loads(unmatched))

    def test_java_enum_callback_uses_current_alignment_result(self):
        source = load_json_data(ROOT / "request_zjlx.json")
        answers = load_json_data(ROOT / "answer_sxzjlx.json")
        expected = {item["desc"]: item["sxcode"] for item in answers}
        source = [item for item in source if item["name"] in expected]
        artifact = {
            "results": [
                {
                    "src_code": item["code"],
                    "src_name": item["name"],
                    "matched_code": expected[item["name"]],
                    "confidence": 0.91,
                    "reason": "名称语义对应",
                }
                for item in source
            ]
        }

        summary, code = _generate_java_enum(
            json.dumps(artifact, ensure_ascii=False),
            "DocumentTypeMapping",
            "DOC_TYPE",
            0.9,
        )

        self.assertIn(f"纳入 {len(source)} 条", summary)
        self.assertIn("待人工确认 0 条", summary)
        self.assertIn("public enum DocumentTypeMapping", code)
        self.assertIn('DOC_TYPE_01("01", "11", "身份证")', code)

    def test_ir_confirmation_tab_loads_all_groups_and_blocks_invalid_export(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        loaded = _load_ir_confirmation(None, json.dumps(artifact, ensure_ascii=False))

        self.assertEqual(9, len(loaded))
        self.assertIn("TX_A", loaded[0])
        self.assertIn("requestFields", loaded[1])
        self.assertIn("CATEGORY_SOURCE", loaded[2])
        self.assertIn("globalSwitchReference", loaded[3])
        self.assertIn("HTTP_EXAMPLE", loaded[4])
        self.assertEqual([], loaded[5])
        self.assertIn("待人工确认 0 项", loaded[7])

        invalid_transactions = json.dumps(
            [
                {
                    "transactionCode": "TX_A",
                    "transactionName": "示例",
                    "entryType": "BAD",
                }
            ],
            ensure_ascii=False,
        )
        with self.assertRaises(gr.Error):
            _export_ir_confirmation(
                invalid_transactions,
                loaded[1],
                loaded[2],
                loaded[3],
                loaded[4],
                [],
            )

    def test_unified_upload_runs_extraction_and_populates_same_page(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )

        fake_session = SimpleNamespace(
            interrupt_payload={
                "partialIr": artifact["partialIr"],
                "pendingConfirmations": artifact["pendingConfirmations"],
                "consistencyFindings": [
                    {
                        "transactionCode": "TX_A",
                        "direction": "request",
                        "jsonPath": "$.requestSerialNo",
                        "declaredValue": 32,
                        "actualValue": {"value": "x" * 33, "length": 33},
                        "sourceLocation": "TX_A request JSON 样例",
                        "severity": "ERROR",
                        "status": "待处理",
                    }
                ],
            }
        )
        progress_updates = []

        def record_progress(value, desc=None, **_kwargs):
            progress_updates.append((value, desc))

        with (
            patch(
                "webapp.app.start_agent_workflow_session", return_value=fake_session
            ) as start_workflow,
            patch("webapp.app.build_confirmation_evidence", return_value={}),
            patch(
                "webapp.app.render_confirmation_evidence_group",
                side_effect=lambda group, _evidence: f"{group} 证据",
            ),
        ):
            updates = list(
                _run_unified_extraction(
                    "example-interface.md", progress=record_progress
                )
            )

        self.assertEqual(2, len(updates))
        self.assertIn("正在执行节点①", updates[0][1])
        completed = updates[-1]
        session_id = completed[0]
        self.assertIn("节点①提取成功", completed[1])
        self.assertIn("TX_A", completed[2])
        self.assertEqual([], completed[7])
        self.assertTrue(completed[11]["visible"])
        self.assertFalse(completed[12]["visible"])
        self.assertTrue(completed[13]["interactive"])
        self.assertEqual(artifact["partialIr"], completed[14])
        self.assertEqual("TX_A", completed[16][0][0])
        self.assertEqual("$.requestSerialNo", completed[16][0][2])
        self.assertEqual(
            [
                "transactions 证据",
                "fieldTables 证据",
                "codeTables 证据",
                "cryptography 证据",
                "communications 证据",
            ],
            list(completed[17:22]),
        )
        self.assertIn(session_id, _WORKFLOW_SESSIONS)
        self.assertIn("读取并解析接口文档", progress_updates[0][1])
        self.assertIn("提取与校验完成", progress_updates[-1][1])

        tracked_services = start_workflow.call_args.kwargs["services"]
        with patch("webapp.app.call_chat_completion", return_value={"ok": True}):
            tracked_services.llm_callable(
                [
                    {
                        "role": "system",
                        "content": "[IR_NARROW_TASK:transactions]",
                    }
                ]
            )
        self.assertIn("正在提取交易清单（第 1 次尝试）", progress_updates[-2][1])
        self.assertIn("交易清单已返回", progress_updates[-1][1])
        _discard_workflow_session(session_id)

    def test_unified_upload_extracts_real_structured_docx_without_llm_reguess(self):
        document = ROOT / "公积金冲还商业贷款接口文档(4).docx"
        with (
            tempfile.TemporaryDirectory(prefix="structured-web-test-") as temp_dir,
            patch("webapp.app.PROJECT_ROOT", Path(temp_dir)),
            patch(
                "webapp.app.call_chat_completion",
                side_effect=AssertionError("结构化表格不应再次调用 LLM"),
            ),
        ):
            completed = list(
                _run_unified_extraction(
                    str(document), progress=lambda *_args, **_kwargs: None
                )
            )[-1]

        session_id = completed[0]
        transactions = json.loads(completed[2])
        field_tables = json.loads(completed[3])
        code_tables = json.loads(completed[4])
        self.assertIn("部分提取成功", completed[1])
        self.assertEqual(4, len(transactions))
        self.assertEqual(4, len(field_tables))
        self.assertEqual(
            126,
            sum(
                len(item["requestFields"]) + len(item["responseFields"])
                for item in field_tables
            ),
        )
        self.assertEqual(147, sum(len(item["values"]) for item in code_tables))
        self.assertEqual(4, len(completed[10]))
        self.assertTrue(completed[11]["visible"])
        self.assertFalse(completed[13]["interactive"])
        self.assertEqual(transactions, completed[14]["transactions"])
        self.assertIn("DOCX 段落 66", completed[17])
        self.assertIn("专线网络", completed[17])
        self.assertIn("DOCX 段落 69", completed[21])
        self.assertIn("接口参数统一采用json格式", completed[21])
        self.assertIn("SM4Utils.encryptEcb", completed[20])
        self.assertNotIn("申请协议文件", completed[20])
        self.assertIn(session_id, _WORKFLOW_SESSIONS)
        _discard_workflow_session(session_id)

    def test_evidence_render_failure_does_not_leak_workflow_session(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        fake_session = SimpleNamespace(
            interrupt_payload={
                "partialIr": artifact["partialIr"],
                "pendingConfirmations": artifact["pendingConfirmations"],
            }
        )

        with (
            patch(
                "webapp.app.start_agent_workflow_session", return_value=fake_session
            ),
            patch(
                "webapp.app.build_confirmation_evidence",
                side_effect=RuntimeError("证据索引失败"),
            ),
        ):
            failed = list(
                _run_unified_extraction(
                    "example-interface.md", progress=lambda *_args, **_kwargs: None
                )
            )[-1]

        self.assertIn("证据索引失败", failed[1])
        self.assertEqual({}, _WORKFLOW_SESSIONS)

    def test_confirmation_forms_initialize_from_real_pending_artifact(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )

        updates = _initialize_confirmation_forms(
            artifact["partialIr"], artifact["pendingConfirmations"]
        )

        self.assertEqual(64, len(updates))
        self.assertEqual(
            ["ZJSZ001", "ZJSZ002", "ZJSZ003", "ZJSZ004"],
            updates[0]["value"],
        )
        self.assertEqual("ENVELOPE_SM2_SM4", updates[28]["value"])
        self.assertTrue(updates[50]["visible"])
        self.assertTrue(updates[53]["visible"])
        self.assertTrue(updates[54]["visible"])
        self.assertIn("跨组校验等待中", updates[55]["value"])
        self.assertTrue(updates[56]["visible"])
        self.assertFalse(updates[63]["value"])

    def test_contextual_evidence_tracks_the_selected_field_and_code_table(self):
        document = ROOT / "公积金冲还商业贷款接口文档(4).docx"
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = artifact["partialIr"]

        field_evidence = _render_current_field_evidence(
            str(document), partial_ir, "ZJSZ002", "REQUEST", "YWSQBH"
        )
        self.assertIn("DOCX 表格 5 第 10 行", field_evidence)
        self.assertIn("YWSQBH", field_evidence)
        self.assertNotIn("SM4Utils", field_evidence)

        code_evidence = _render_current_code_evidence(
            str(document), partial_ir, "SOURCE_5_1"
        )
        self.assertIn("DOCX 表格 11", code_evidence)
        self.assertIn("5.1证件类型表", code_evidence)
        self.assertNotIn("DOCX 表格 12", code_evidence)

    def test_confirmation_forms_do_not_copy_first_transaction_evidence(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        partial_ir["cryptography"]["policies"][1]["algorithms"]["mode"] = "GCM"
        partial_ir["communications"][0]["characterEncoding"] = "UTF-8"
        partial_ir["communications"][1]["characterEncoding"] = "GBK"

        updates = _initialize_confirmation_forms(
            partial_ir, artifact["pendingConfirmations"]
        )

        self.assertIsNone(updates[31]["value"])
        self.assertIsNone(updates[41]["value"])

    def test_deployment_shortcut_keeps_known_fields_editable(self):
        updates = _crypto_deployment_updates(
            True,
            "ENVELOPE_SM2_SM4",
            "CONFIG_ITEM",
            "CONFIG_ITEM",
            "SECRET_ALIAS",
        )

        self.assertTrue(updates[0]["interactive"])
        self.assertTrue(updates[4]["interactive"])
        self.assertTrue(updates[5]["interactive"])
        self.assertTrue(updates[10]["interactive"])

    def test_custom_discriminators_reveal_every_possible_conditional_control(self):
        crypto_updates = _crypto_scheme_updates(None, False, "文档描述了一套加密流程")
        self.assertTrue(crypto_updates[2]["visible"])
        self.assertTrue(crypto_updates[3]["visible"])

        communication_updates = _communication_entry_updates(
            None, "对方会建立一条持续连接"
        )
        self.assertTrue(communication_updates[1]["visible"])
        self.assertTrue(communication_updates[2]["visible"])

        framing_updates = _socket_framing_updates(None, "报文里说明了结束边界")
        self.assertTrue(all(update["visible"] for update in framing_updates))
        self.assertTrue(_code_scope_update(None, "只在部分交易中使用")["visible"])
        self.assertTrue(
            _field_target_type_update(None, "这是由多项组成的列表")["visible"]
        )

        rendered_config = repr(build_app().config)
        for callback_name in (
            "_crypto_scheme_updates",
            "_communication_entry_updates",
            "_socket_framing_updates",
            "_code_scope_update",
            "_field_target_type_update",
        ):
            self.assertIn(callback_name, rendered_config)

    def test_crypto_deployment_preview_shows_exact_tbd_values_before_commit(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        cryptography = partial_ir["cryptography"]
        cryptography.pop("globalSwitchReference")
        policy = cryptography["policies"][0]
        policy.pop("enabledReference")
        policy["algorithms"].pop("mode")
        policy.pop("ciphertextEncoding")
        policy["sessionKey"].pop("lengthBytes")
        for key_reference in policy["keyReferences"]:
            key_reference.pop("reference")
        pending = [
            {
                "path": "$.cryptography",
                "taskId": "cryptography",
                "reason": "部署参数待确认",
            },
            {"path": "$", "taskId": "crossGroupValidation"},
        ]
        before = copy.deepcopy((partial_ir, pending))

        preview = _prepare_crypto_confirmation_preview(
            partial_ir,
            pending,
            ["TX_A"],
            "CONFIG_ITEM",
            "",
            "",
            "ENVELOPE_SM2_SM4",
            "",
            "CONFIG_ITEM",
            "",
            "",
            None,
            "",
            None,
            "",
            "SECRET_ALIAS",
            "",
            "",
            "",
            "",
            None,
            "",
            True,
        )

        self.assertEqual(before, (partial_ir, pending))
        summary = preview[1]
        for expected in (
            "TBD_GLOBAL_CRYPTO_SWITCH",
            "TBD_TX_A_CRYPTO_POLICY_SWITCH",
            "TBD_TX_A_CRYPTO_MODE",
            "TBD_TX_A_CIPHERTEXT_ENCODING",
            "TBD_TX_A_PEER_PUBLIC_KEY",
            "TBD_TX_A_SELF_PRIVATE_KEY",
            "TBD_TX_A_SESSION_KEY_LENGTH_BYTES",
        ):
            self.assertIn(expected, summary)
        self.assertIn("#### 实际写入后的加密结果", summary)

        confirmed_ir, remaining = _confirm_crypto_guidance(
            preview[0], partial_ir, pending
        )[:2]
        self.assertEqual([], remaining)
        confirmed_crypto = confirmed_ir["cryptography"]
        self.assertEqual(
            "TBD_GLOBAL_CRYPTO_SWITCH",
            confirmed_crypto["globalSwitchReference"]["referenceName"],
        )
        confirmed_policy = confirmed_crypto["policies"][0]
        self.assertEqual(
            "TBD_TX_A_CRYPTO_MODE",
            confirmed_policy["algorithms"]["mode"]["referenceName"],
        )
        self.assertEqual(
            "TBD_TX_A_CIPHERTEXT_ENCODING",
            confirmed_policy["ciphertextEncoding"]["referenceName"],
        )
        self.assertEqual(
            "TBD_TX_A_SESSION_KEY_LENGTH_BYTES",
            confirmed_policy["sessionKey"]["lengthBytes"]["referenceName"],
        )
        key_names = {
            item["reference"]["referenceName"]
            for item in confirmed_policy["keyReferences"]
        }
        self.assertEqual(
            {"TBD_TX_A_PEER_PUBLIC_KEY", "TBD_TX_A_SELF_PRIVATE_KEY"}, key_names
        )

    def test_blank_http_endpoint_preview_and_commit_use_the_same_final_paths(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        pending = copy.deepcopy(artifact["pendingConfirmations"])
        codes = [item["transactionCode"] for item in partial_ir["transactions"]]
        expected_paths = [f"/gjj/{code.lower()}" for code in codes]
        before = copy.deepcopy((partial_ir, pending))

        preview = _prepare_communication_confirmation_preview(
            partial_ir,
            pending,
            codes,
            "HTTP",
            "",
            "JSON",
            "",
            "UTF-8",
            "",
            "METHOD_LEVEL",
            "",
            "",
            "",
            "application/json",
            "",
            None,
            "",
            "",
            "",
            None,
            "",
            "",
            "",
            None,
            "",
        )

        self.assertEqual(before, (partial_ir, pending))
        self.assertEqual(
            "/gjj/{transactionCode}", preview[0]["values"]["endpointTemplate"]
        )
        self.assertIn("#### 实际写入后的通讯结果", preview[1])
        for endpoint_path in expected_paths:
            self.assertIn(endpoint_path, preview[1])

        confirmed_ir = _confirm_communication_guidance(preview[0], partial_ir, pending)[
            0
        ]
        actual_paths = [
            item["http"]["endpointPath"] for item in confirmed_ir["communications"]
        ]
        self.assertEqual(expected_paths, actual_paths)

    def test_crypto_confirmation_can_defer_without_manual_values(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        cryptography = partial_ir["cryptography"]
        cryptography.pop("globalSwitchReference")
        policy = cryptography["policies"][0]
        policy.pop("enabledReference")
        policy["algorithms"].pop("mode")
        policy.pop("ciphertextEncoding")
        policy["sessionKey"].pop("lengthBytes")
        for key_reference in policy["keyReferences"]:
            key_reference.pop("reference")
        pending = [
            {
                "path": "$.cryptography",
                "taskId": "cryptography",
                "reason": "部署参数待确认",
            },
            {"path": "$", "taskId": "crossGroupValidation"},
        ]

        result = _apply_crypto_confirmation_form(
            partial_ir,
            pending,
            ["TX_A"],
            "",
            "",
            "ENVELOPE_SM2_SM4",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            None,
            True,
        )

        self.assertEqual([], result[1])
        cryptography = result[0]["cryptography"]
        self.assertEqual(
            "DEPLOYMENT_PLACEHOLDER",
            cryptography["globalSwitchReference"]["referenceType"],
        )
        policy = cryptography["policies"][0]
        self.assertIsInstance(policy["algorithms"]["mode"], dict)
        self.assertIsInstance(policy["sessionKey"]["lengthBytes"], dict)
        self.assertNotIn("PLATFORM_DEFAULT", json.dumps(cryptography))
        initialized = _initialize_confirmation_forms(result[0], [])
        self.assertEqual("PLATFORM_DEFAULT", initialized[31]["value"])
        self.assertTrue(initialized[63]["value"])

    def test_progress_bar_and_status_name_the_current_node_action(self):
        progress_html = _workflow_progress_bar("generation")

        self.assertEqual(1, progress_html.count('aria-current="step"'))
        self.assertIn("<strong>生成</strong>", progress_html)
        self.assertIn("按固定模板生成工程", progress_html)
        self.assertIn(
            "javac 零警告编译",
            _workflow_progress({"generate": {"generationAttempts": 2}}),
        )

    def test_javac_diagnostics_show_file_line_and_error(self):
        report_path = (
            ROOT
            / "generated/web-runs/eb309543c66a4ed6be5e6508e391794b"
            / "validation-report.json"
        )
        report = json.loads(report_path.read_text(encoding="utf-8"))

        rows = _validation_diagnostic_rows(report, Path(report["project"]))

        self.assertEqual(4, len(rows))
        self.assertTrue(rows[0][1].endswith("Zjsz001InteractImpl.java"))
        self.assertEqual(9, rows[0][2])
        self.assertIn("未覆盖", rows[0][3])
        self.assertIn("public final class", rows[0][3])

    def test_validation_gate_rows_explain_default_and_extension_checks(self):
        default_report = {
            "checks": [
                {
                    "id": "compile",
                    "name": "Java 编译（零警告）",
                    "passed": True,
                    "details": {"options": ["--release", "8", "-Werror"]},
                    "issues": [],
                },
                {"id": "business_stubs", "passed": True, "issues": []},
                {"id": "key_literals", "passed": True, "issues": []},
                {"id": "ir_landing", "passed": True, "issues": []},
            ]
        }

        default_rows = _validation_rows(default_report)

        self.assertEqual(4, len(default_rows))
        self.assertTrue(all(len(row) == 5 for row in default_rows))
        self.assertEqual(
            ["编译验证", "业务留桩", "密钥字面量扫描", "IR 落地一致性"],
            [row[0] for row in default_rows],
        )
        self.assertIn("Java 8", default_rows[0][1])
        self.assertIn("TODO", default_rows[1][1])
        self.assertIn("硬编码", default_rows[2][1])
        self.assertIn("交易、字段、码值", default_rows[3][1])

        extension_report = {
            "checks": [
                {"id": "blueprint_contract", "passed": True, "issues": []},
                {"id": "change_integrity", "passed": True, "issues": []},
                {"id": "blueprint_artifacts", "passed": True, "issues": []},
                {
                    "id": "runtime_wiring",
                    "passed": False,
                    "status": "warning",
                    "details": {"checkedEntryCount": 1},
                    "issues": [
                        {"message": "入口类 X 未声明 HTTP 路由注解，需人工注册。"}
                    ],
                },
                {"id": "key_literals", "passed": True, "issues": []},
                {
                    "id": "compile",
                    "passed": False,
                    "details": {"tool": "mvn"},
                    "issues": [{"message": "工程编译或测试失败。"}],
                },
                {"id": "future_guard", "passed": True, "issues": []},
            ]
        }

        extension_rows = _validation_rows(extension_report)

        self.assertEqual(7, len(extension_rows))
        self.assertEqual("生成蓝图契约", extension_rows[0][0])
        self.assertIn("受保护目录", extension_rows[1][1])
        self.assertIn("DTO 字段", extension_rows[2][1])
        self.assertEqual("提示", extension_rows[3][2])
        self.assertIn("人工注册", extension_rows[3][1])
        self.assertIn("Maven", extension_rows[5][1])
        self.assertEqual("失败", extension_rows[5][2])
        self.assertEqual(1, extension_rows[5][3])
        self.assertEqual("future_guard", extension_rows[6][0])
        self.assertIn("系统扩展", extension_rows[6][1])

    def test_javac_diagnostics_fall_back_when_no_file_location_exists(self):
        report = {
            "checks": [
                {
                    "id": "compile",
                    "name": "Java 编译（零警告）",
                    "passed": False,
                    "details": {"diagnostics": ["error: invalid flag: -Werror"]},
                    "issues": [{"message": "javac 编译或零警告门禁失败"}],
                }
            ]
        }

        rows = _validation_diagnostic_rows(report)

        self.assertEqual(1, len(rows))
        self.assertEqual("", rows[0][1])
        self.assertIsNone(rows[0][2])
        self.assertIn("invalid flag", rows[0][3])

    def test_field_and_code_pending_callbacks_use_forms_not_json(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        valid_ir = artifact["partialIr"]

        field_ir = copy.deepcopy(valid_ir)
        field = field_ir["fieldTables"][0]["requestFields"][0]
        expected_target_type = field["type"].pop("targetType")
        field_pending = [
            {
                "path": "$.fieldTables[TX_A]",
                "taskId": "fieldTables:TX_A",
                "reason": "targetType 待确认",
            },
            {"path": "$", "taskId": "crossGroupValidation"},
        ]
        field_result = _apply_field_confirmation_form(
            field_ir,
            field_pending,
            "TX_A",
            "REQUEST",
            field["name"],
            field["description"],
            field["type"]["documentType"],
            expected_target_type,
            field["required"],
            field["type"].get("length"),
            field["type"].get("precision"),
            field["type"].get("scale"),
            field["type"].get("itemType"),
            field.get("note", ""),
            field.get("codeDimension", ""),
            field.get("formatHint", ""),
            False,
        )
        self.assertEqual([], field_result[1])

        code_ir = copy.deepcopy(valid_ir)
        expected_table = code_ir["codeTables"].pop(0)
        code_pending = [
            {
                "path": "$.codeTables",
                "taskId": "codeTables",
                "reason": "码表待确认",
            },
            {"path": "$", "taskId": "crossGroupValidation"},
        ]
        code_result = _apply_code_confirmation_form(
            code_ir,
            code_pending,
            "__new__",
            expected_table["codeSetId"],
            expected_table["dimensionName"],
            expected_table["dimensionDescription"],
            expected_table["codeSetRole"],
            expected_table["scope"],
            expected_table["transactionCodes"],
            [[item["code"], item["meaning"]] for item in expected_table["values"]],
        )
        self.assertEqual([], code_result[1])
        self.assertTrue(code_result[10]["interactive"])

    def test_all_real_pending_groups_require_preview_then_second_confirmation(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        pending = copy.deepcopy(artifact["pendingConfirmations"])
        codes = [item["transactionCode"] for item in partial_ir["transactions"]]

        before = copy.deepcopy((partial_ir, pending))
        transaction_preview = _prepare_transaction_confirmation_preview(
            partial_ir, pending, codes, "HTTP", ""
        )
        self.assertEqual(before, (partial_ir, pending))
        self.assertIn("确认后才会真正写入 IR", transaction_preview[1])
        partial_ir, pending = _confirm_transaction_guidance(
            transaction_preview[0], partial_ir, pending
        )[:2]
        self.assertEqual(
            {"HTTP"}, {item["entryType"] for item in partial_ir["transactions"]}
        )

        before = copy.deepcopy((partial_ir, pending))
        crypto_preview = _prepare_crypto_confirmation_preview(
            partial_ir,
            pending,
            codes,
            "CONFIG_ITEM",
            "",
            "adapter.crypto.enabled",
            "ENVELOPE_SM2_SM4",
            "",
            "CONFIG_ITEM",
            "",
            "adapter.crypto.policy-enabled",
            "ECB",
            "",
            "BASE64",
            "",
            "SECRET_ALIAS",
            "",
            "gjj/peer-public-key",
            "gjj/self-private-key",
            "",
            16,
            "",
            False,
        )
        self.assertEqual(before, (partial_ir, pending))
        self.assertIn("cryptography.policies[*].schemeId", crypto_preview[1])
        partial_ir, pending = _confirm_crypto_guidance(
            crypto_preview[0], partial_ir, pending
        )[:2]
        self.assertEqual(
            {"BASE64"},
            {
                item["ciphertextEncoding"]
                for item in partial_ir["cryptography"]["policies"]
            },
        )

        ai_requests = []

        def http_post_ai(messages):
            request = json.loads(messages[1]["content"])
            ai_requests.append(request)
            self.assertEqual({"entryType": "普通 HTTP POST"}, request["userAnswers"])
            return {
                "requestId": request["requestId"],
                "results": [{"field": "entryType", "value": "HTTP"}],
            }

        before = copy.deepcopy((partial_ir, pending))
        communication_preview = _prepare_communication_confirmation_preview(
            partial_ir,
            pending,
            codes,
            None,
            "普通 HTTP POST",
            "JSON",
            "",
            "UTF-8",
            "",
            "METHOD_LEVEL",
            "",
            "/gjj/{transactionCode}",
            "",
            "application/json",
            "",
            None,
            "",
            "",
            "",
            None,
            "",
            "",
            "",
            None,
            "",
            llm_callable=http_post_ai,
        )
        self.assertEqual(before, (partial_ir, pending))
        self.assertEqual(1, len(ai_requests))
        self.assertIn("entryType", communication_preview[0]["used_ai_fields"])
        self.assertIn("AI 已把你的文字描述转换", communication_preview[1])
        partial_ir, pending = _confirm_communication_guidance(
            communication_preview[0], partial_ir, pending
        )[:2]

        self.assertEqual([], pending)
        self.assertEqual(
            {"HTTP"}, {item["entryType"] for item in partial_ir["communications"]}
        )
        self.assertEqual(
            {"POST"},
            {item["http"]["method"] for item in partial_ir["communications"]},
        )

    def test_synthetic_field_and_code_groups_require_preview_then_confirmation(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        valid_ir = artifact["partialIr"]

        field_ir = copy.deepcopy(valid_ir)
        field = field_ir["fieldTables"][0]["requestFields"][0]
        expected_target_type = field["type"].pop("targetType")
        field_pending = [
            {
                "path": "$.fieldTables[TX_A]",
                "taskId": "fieldTables:TX_A",
                "reason": "targetType 待确认",
            },
            {"path": "$", "taskId": "crossGroupValidation"},
        ]
        field_before = copy.deepcopy((field_ir, field_pending))
        field_preview = _prepare_field_confirmation_preview(
            field_ir,
            field_pending,
            "TX_A",
            "REQUEST",
            field["name"],
            field["description"],
            field["type"]["documentType"],
            expected_target_type,
            "",
            field["required"],
            "",
            field["type"].get("length"),
            "",
            field["type"].get("precision"),
            "",
            field["type"].get("scale"),
            "",
            field["type"].get("itemType"),
            "",
            field.get("note", ""),
            field.get("codeDimension", ""),
            field.get("formatHint", ""),
            False,
        )
        self.assertEqual(field_before, (field_ir, field_pending))
        self.assertIn("type.targetType", field_preview[1])
        field_result = _confirm_field_guidance(
            field_preview[0], field_ir, field_pending
        )
        self.assertEqual([], field_result[1])
        self.assertEqual(
            expected_target_type,
            field_result[0]["fieldTables"][0]["requestFields"][0]["type"]["targetType"],
        )

        code_ir = copy.deepcopy(valid_ir)
        expected_table = code_ir["codeTables"].pop(0)
        code_pending = [
            {
                "path": "$.codeTables",
                "taskId": "codeTables",
                "reason": "码表待确认",
            },
            {"path": "$", "taskId": "crossGroupValidation"},
        ]
        value_rows = [
            [item["code"], item["meaning"]] for item in expected_table["values"]
        ]
        code_before = copy.deepcopy((code_ir, code_pending))
        code_preview = _prepare_code_confirmation_preview(
            code_ir,
            code_pending,
            "__new__",
            expected_table["codeSetId"],
            expected_table["dimensionName"],
            expected_table["dimensionDescription"],
            expected_table["codeSetRole"],
            "",
            expected_table["scope"],
            "",
            expected_table["transactionCodes"],
            value_rows,
        )
        self.assertEqual(code_before, (code_ir, code_pending))
        self.assertIn("codeTables[*].codeSetRole", code_preview[1])
        code_result = _confirm_code_guidance(code_preview[0], code_ir, code_pending)
        self.assertEqual([], code_result[1])
        restored_table = next(
            item
            for item in code_result[0]["codeTables"]
            if item["codeSetId"] == expected_table["codeSetId"]
        )
        self.assertEqual(expected_table, restored_table)

    def test_real_pending_callbacks_auto_pass_cross_group_validation(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        pending = copy.deepcopy(artifact["pendingConfirmations"])
        codes = [item["transactionCode"] for item in partial_ir["transactions"]]

        transaction_result = _apply_transaction_confirmation_form(
            partial_ir, pending, codes, "HTTP"
        )
        partial_ir, pending = transaction_result[:2]
        self.assertIn("crossGroupValidation", {item["taskId"] for item in pending})

        crypto_result = _apply_crypto_confirmation_form(
            partial_ir,
            pending,
            codes,
            "CONFIG_ITEM",
            "adapter.crypto.enabled",
            "ENVELOPE_SM2_SM4",
            "CONFIG_ITEM",
            "adapter.crypto.policy-enabled",
            "ECB",
            "BASE64",
            "SECRET_ALIAS",
            "gjj/peer-public-key",
            "gjj/self-private-key",
            "",
            16,
        )
        partial_ir, pending = crypto_result[:2]

        communication_result = _apply_communication_confirmation_form(
            partial_ir,
            pending,
            codes,
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            "",
            "application/json",
            "",
            "",
            None,
            "",
            None,
        )

        self.assertEqual([], communication_result[1])
        self.assertTrue(communication_result[10]["interactive"])
        self.assertIn("跨组校验已自动通过", communication_result[11])
        self.assertEqual(
            [f"/gjj/{code.lower()}" for code in codes],
            [
                item["http"]["endpointPath"]
                for item in communication_result[0]["communications"]
            ],
        )

    @unittest.skipUnless(shutil.which("javac"), "javac is required")
    def test_real_pending_blank_endpoint_completes_generation_and_validation(self):
        artifact = json.loads(
            (
                ROOT
                / "generated/web-runs/809a67fd7ddc4a148cb11b4ca8e38699"
                / "node1-extraction.json"
            ).read_text(encoding="utf-8")
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        pending = copy.deepcopy(artifact["pendingConfirmations"])
        codes = [item["transactionCode"] for item in partial_ir["transactions"]]

        partial_ir, pending = _apply_transaction_confirmation_form(
            partial_ir, pending, codes, "HTTP"
        )[:2]
        partial_ir, pending = _apply_crypto_confirmation_form(
            partial_ir,
            pending,
            codes,
            "CONFIG_ITEM",
            "adapter.crypto.enabled",
            "ENVELOPE_SM2_SM4",
            "CONFIG_ITEM",
            "adapter.crypto.policy-enabled",
            "ECB",
            "BASE64",
            "SECRET_ALIAS",
            "gjj/peer-public-key",
            "gjj/self-private-key",
            "",
            16,
        )[:2]
        partial_ir, pending = _apply_communication_confirmation_form(
            partial_ir,
            pending,
            codes,
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            "",
            "application/json",
            "",
            "",
            None,
            "",
            None,
        )[:2]
        self.assertEqual([], pending)

        with tempfile.TemporaryDirectory(
            prefix="real-confirmation-default-endpoint-"
        ) as temp_dir:
            session = start_agent_workflow_session(
                ROOT / "公积金冲还商业贷款接口文档(4).docx",
                Path(temp_dir) / "run",
                services=WorkflowServices(
                    extract=lambda *_args, **_kwargs: copy.deepcopy(artifact)
                ),
            )
            session_id = _store_workflow_session(session)
            completed = list(
                _continue_unified_workflow(session_id, partial_ir, pending)
            )[-1]

            self.assertIn("五节点工作流已完成", completed[0])
            self.assertIn("4/4 项通过", completed[3])
            self.assertTrue(Path(completed[5]).is_dir())
            self.assertNotIn(session_id, _WORKFLOW_SESSIONS)

    def test_extraction_status_distinguishes_empty_partial_and_valid_results(self):
        empty_ir = {
            "irVersion": "1.0.0",
            "transactions": [],
            "fieldTables": [],
            "codeTables": [],
            "cryptography": {},
            "communications": [],
        }
        pending = [
            {
                "path": "$.transactions",
                "taskId": "transactions",
                "reason": "$: [] should be non-empty",
            }
        ]
        self.assertIn(
            "未获得可用的接口核心结构",
            _extraction_status(empty_ir, pending),
        )
        self.assertIn("不要为继续流程而编造", _extraction_status(empty_ir, pending))

        partial_ir = copy.deepcopy(empty_ir)
        partial_ir["transactions"] = [
            {
                "transactionCode": "TX_A",
                "transactionName": "示例交易",
                "entryType": "HTTP",
            }
        ]
        self.assertIn("部分提取成功", _extraction_status(partial_ir, pending))

        valid_ir = copy.deepcopy(partial_ir)
        valid_ir["codeTables"] = []
        self.assertIn("提取成功", _extraction_status(valid_ir, []))
        self.assertNotIn("未获得", _extraction_status(valid_ir, []))

    def test_unified_upload_blocks_when_all_core_structures_are_empty(self):
        partial_ir = {
            "irVersion": "1.0.0",
            "transactions": [],
            "fieldTables": [],
            "codeTables": [],
            "cryptography": {},
            "communications": [],
        }
        pending = [
            {
                "path": "$.transactions",
                "taskId": "transactions",
                "reason": "$: [] should be non-empty",
                "status": "待人工确认",
                "attempts": 3,
            }
        ]
        fake_session = SimpleNamespace(
            interrupt_payload={
                "partialIr": partial_ir,
                "pendingConfirmations": pending,
            }
        )
        with (
            patch(
                "webapp.app.start_agent_workflow_session", return_value=fake_session
            ),
            patch("webapp.app.build_confirmation_evidence", return_value={}),
            patch(
                "webapp.app.render_confirmation_evidence_group",
                return_value="文档中未找到相关描述",
            ),
        ):
            completed = list(
                _run_unified_extraction(
                    "research-paper.docx", progress=lambda *_args, **_kwargs: None
                )
            )[-1]

        self.assertEqual("", completed[0])
        self.assertIn("未获得可用的接口核心结构", completed[1])
        self.assertTrue(completed[11]["visible"])
        self.assertFalse(completed[13]["interactive"])
        self.assertEqual({}, _WORKFLOW_SESSIONS)

    def test_unified_upload_surfaces_extraction_error_in_page(self):
        with patch(
            "webapp.app.start_agent_workflow_session",
            side_effect=RuntimeError("未设置 DEEPSEEK_API_KEY"),
        ):
            updates = list(_run_unified_extraction("example-interface.md"))

        failed = updates[-1]
        self.assertIn("节点①失败", failed[1])
        self.assertIn("DEEPSEEK_API_KEY", failed[1])
        self.assertFalse(failed[11]["visible"])
        self.assertFalse(failed[12]["visible"])
        self.assertFalse(failed[13]["interactive"])

    def test_unified_continue_blocks_unresolved_confirmation(self):
        partial_ir = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )["partialIr"]
        updates = list(
            _continue_unified_workflow(
                "missing-session",
                partial_ir,
                [{"path": "$.transactions", "taskId": "transactions"}],
            )
        )

        self.assertEqual(1, len(updates))
        self.assertIn("部分提取成功", updates[0][0])

    @unittest.skipUnless(shutil.which("javac"), "javac is required")
    def test_unified_continue_generates_validated_downloads_and_cleans_session(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        partial_ir = artifact["partialIr"]

        with tempfile.TemporaryDirectory(prefix="web-workflow-test-") as temp_dir:
            session = start_agent_workflow_session(
                ROOT / "ir/example-interface-document.md",
                Path(temp_dir) / "run",
                services=WorkflowServices(
                    extract=lambda *_args, **_kwargs: copy.deepcopy(artifact)
                ),
            )
            session_id = _store_workflow_session(session)
            updates = list(
                _continue_unified_workflow(
                    session_id,
                    partial_ir,
                    [],
                )
            )
            completed = updates[-1]

            self.assertEqual(15, len(completed))
            self.assertIn("五节点工作流已完成", completed[0])
            self.assertTrue(completed[1]["visible"])
            self.assertTrue(any(row[0] == "Java 源码" for row in completed[2]))
            self.assertIn("4/4 项通过", completed[3])
            self.assertEqual(4, len(completed[4]))
            self.assertTrue(Path(completed[5]).is_dir())
            self.assertTrue(Path(completed[6]).is_file())
            self.assertTrue(Path(completed[7]).is_file())
            self.assertTrue(Path(completed[8]).is_file())
            self.assertNotIn(session_id, _WORKFLOW_SESSIONS)
            self.assertEqual([], completed[9])
            self.assertIn(f"共 {len(completed[2])} 个文件", completed[11])
            self.assertEqual(
                {"README.md", "pom.xml", "generation-manifest.json"},
                {row[1] for row in completed[12]},
            )
            self.assertEqual(3, len(completed[12]))
            self.assertFalse(completed[13]["visible"])
            self.assertFalse(completed[13]["open"])
            self.assertFalse(completed[14]["open"])

            with zipfile.ZipFile(completed[6]) as archive:
                self.assertFalse(
                    any(Path(name).name == ".env" for name in archive.namelist())
                )

    def test_failed_workflow_expands_javac_diagnostics(self):
        artifact = json.loads(
            (ROOT / "generated/example-node1-extraction.json").read_text(
                encoding="utf-8"
            )
        )
        partial_ir = artifact["partialIr"]

        with tempfile.TemporaryDirectory(prefix="web-workflow-failure-") as temp_dir:
            run_dir = Path(temp_dir) / "run"
            project_path = run_dir / "java-project"
            source_path = project_path / "src/main/java/example/Broken.java"
            source_path.parent.mkdir(parents=True)
            source_path.write_text("package example; class Broken {}\n", encoding="utf-8")
            for relative in ("README.md", "pom.xml", "generation-manifest.json"):
                (project_path / relative).write_text("test\n", encoding="utf-8")

            diagnostic = f"{source_path}:1: error: cannot find symbol"
            report = {
                "passed": False,
                "summary": {"passed": 3, "total": 4, "issueCount": 1},
                "checks": [
                    {
                        "id": "compile",
                        "name": "Java 编译（零警告）",
                        "passed": False,
                        "details": {"diagnostics": [diagnostic]},
                        "issues": [
                            {
                                "message": "javac 编译失败",
                                "diagnostics": [diagnostic],
                            }
                        ],
                    }
                ],
            }
            validation_path = run_dir / "validation-report.json"
            validation_path.write_text(json.dumps(report), encoding="utf-8")
            final_state = {
                "validationReport": report,
                "generatedProjectPath": str(project_path),
                "validationPassed": False,
                "generationAttempts": 1,
                "validationReportPath": str(validation_path),
            }
            session = SimpleNamespace(run_dir=run_dir)
            session_id = _store_workflow_session(session)

            with (
                patch(
                    "webapp.app.workflow_session_state",
                    side_effect=[{"status": "waiting_confirmation"}, final_state],
                ),
                patch(
                    "webapp.app.stream_agent_workflow_session",
                    return_value=iter([{"failure": {"validationPassed": False}}]),
                ),
            ):
                completed = list(
                    _continue_unified_workflow(session_id, partial_ir, [])
                )[-1]

        self.assertEqual(15, len(completed))
        self.assertIn("工作流已结束", completed[0])
        self.assertIn("验证未通过", completed[3])
        self.assertEqual(1, len(completed[9]))
        self.assertEqual("src/main/java/example/Broken.java", completed[9][0][1])
        self.assertIn("cannot find symbol", completed[9][0][3])
        self.assertTrue(completed[13]["visible"])
        self.assertTrue(completed[13]["open"])
        self.assertFalse(completed[14]["open"])
        self.assertNotIn(session_id, _WORKFLOW_SESSIONS)


if __name__ == "__main__":
    unittest.main()
