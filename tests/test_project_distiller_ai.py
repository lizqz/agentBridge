from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.llm import LLMConfigurationError, LLMRequestError, LLMResponse
from project_distiller.ai_analysis import (
    ARCHITECTURE_FIT_WARNING,
    AIAnalysisError,
    _interpretation_messages,
    analyze_classes_with_ai,
    assess_architecture_fit,
    generate_ai_interpretation,
    render_architecture_fit_markdown,
)
from project_distiller.models import DependencyEdge, JavaClass


class EchoClassificationLLM:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    def __call__(self, messages):
        payload = json.loads(messages[1]["content"])
        self.payloads.append(payload)
        return {
            "requestId": payload["requestId"],
            "batchId": payload["batchId"],
            "results": [
                {
                    "className": item["className"],
                    "layer": "entry"
                    if item["className"].endswith("Controller")
                    else "adaptation",
                    "rationale": "控制入口特征明确"
                    if item["className"].endswith("Controller")
                    else "根据现有源码归入适配职责",
                }
                for item in payload["classes"]
            ],
        }


class MismatchedEchoLLM:
    """Return a valid classification while echoing the ids imperfectly."""

    def __init__(self, *, drop_ids: bool = False) -> None:
        self.drop_ids = drop_ids
        self.payloads: list[dict] = []

    def __call__(self, messages):
        payload = json.loads(messages[1]["content"])
        self.payloads.append(payload)
        response = {
            "requestId": payload["requestId"][:-1] + "2",
            "batchId": payload["batchId"],
            "results": [
                {
                    "className": item["className"],
                    "layer": "entry",
                    "rationale": "回显 id 有偏差时仍应继续校验分类结果",
                }
                for item in payload["classes"]
            ],
        }
        if self.drop_ids:
            response.pop("requestId")
            response.pop("batchId")
        return response


class ProjectDistillerAIClassificationTests(unittest.TestCase):
    def test_batches_full_source_and_typed_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_by_name = {
                "demo.AController": "package demo; class AController { B b; }\n",
                "demo.B": "package demo; class B {}\n",
                "demo.C": "package demo; class C {}\n",
            }
            classes = []
            for qualified_name, source in source_by_name.items():
                filename = qualified_name.rsplit(".", 1)[-1] + ".java"
                (root / filename).write_text(source, encoding="utf-8")
                classes.append(
                    JavaClass(
                        qualified_name=qualified_name,
                        simple_name=qualified_name.rsplit(".", 1)[-1],
                        package_name="demo",
                        source_file=filename,
                    )
                )
            edges = [
                DependencyEdge(
                    source="demo.AController",
                    target="demo.B",
                    types=("Call", "Import"),
                )
            ]
            fake = EchoClassificationLLM()
            progress_events = []

            result = analyze_classes_with_ai(
                root,
                classes,
                edges,
                llm_callable=fake,
                max_batch_classes=2,
                progress_callback=lambda *event: progress_events.append(event),
            )

        self.assertEqual(2, result.batch_count)
        self.assertEqual(set(source_by_name), set(result.decisions))
        sent_items = [item for payload in fake.payloads for item in payload["classes"]]
        sent_by_name = {item["className"]: item for item in sent_items}
        self.assertEqual(
            source_by_name["demo.AController"],
            sent_by_name["demo.AController"]["sourceCode"],
        )
        self.assertEqual(
            [{"target": "demo.B", "types": ["Call", "Import"]}],
            sent_by_name["demo.AController"]["outgoingDependencies"],
        )
        self.assertEqual(
            [{"source": "demo.AController", "types": ["Call", "Import"]}],
            sent_by_name["demo.B"]["incomingDependencies"],
        )
        rendered_prompts = json.dumps(fake.payloads, ensure_ascii=False).lower()
        self.assertNotIn("human_annotation", rendered_prompts)
        self.assertNotIn("rule_result", rendered_prompts)
        self.assertEqual(
            [(1, 2, 1, 2, 2), (2, 2, 1, 2, 1)],
            progress_events,
        )

    def test_mismatched_request_id_echo_is_warning_not_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "DemoController.java").write_text(
                "package demo; class DemoController {}\n", encoding="utf-8"
            )
            classes = [
                JavaClass(
                    qualified_name="demo.DemoController",
                    simple_name="DemoController",
                    package_name="demo",
                    source_file="DemoController.java",
                )
            ]
            with self.assertLogs(
                "project_distiller.ai_analysis", level="WARNING"
            ) as captured:
                result = analyze_classes_with_ai(
                    root, classes, [], llm_callable=MismatchedEchoLLM()
                )

        self.assertEqual({"demo.DemoController"}, set(result.decisions))
        self.assertTrue(
            any("回显 id 不一致" in line for line in captured.output),
            captured.output,
        )

    def test_missing_echo_ids_are_tolerated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "DemoController.java").write_text(
                "package demo; class DemoController {}\n", encoding="utf-8"
            )
            classes = [
                JavaClass(
                    qualified_name="demo.DemoController",
                    simple_name="DemoController",
                    package_name="demo",
                    source_file="DemoController.java",
                )
            ]
            with self.assertLogs(
                "project_distiller.ai_analysis", level="WARNING"
            ) as captured:
                result = analyze_classes_with_ai(
                    root,
                    classes,
                    [],
                    llm_callable=MismatchedEchoLLM(drop_ids=True),
                )

        self.assertEqual({"demo.DemoController"}, set(result.decisions))
        self.assertTrue(
            any("回显 id 不一致" in line for line in captured.output),
            captured.output,
        )

    def test_missing_results_is_still_rejected(self):
        from project_distiller.ai_analysis import _validate_classification_payload

        with self.assertRaisesRegex(ValueError, "缺少 results"):
            _validate_classification_payload(
                {},
                request_id="request",
                batch_id="batch",
                expected_names=[],
            )

    def test_missing_class_retries_then_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "A.java").write_text("class A {}", encoding="utf-8")
            java_class = JavaClass("A", "A", "", "A.java")
            calls = 0
            progress_events = []

            def missing(_messages):
                nonlocal calls
                calls += 1
                payload = json.loads(_messages[1]["content"])
                return {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [],
                }

            with self.assertRaisesRegex(AIAnalysisError, "2 次尝试"):
                analyze_classes_with_ai(
                    root,
                    [java_class],
                    [],
                    llm_callable=missing,
                    progress_callback=lambda *event: progress_events.append(event),
                )
        self.assertEqual(2, calls)
        self.assertEqual(
            [(1, 1, 1, 2, 1), (1, 1, 2, 2, 1)],
            progress_events,
        )

    def test_configuration_error_is_not_retried(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "A.java").write_text("class A {}", encoding="utf-8")
            calls = 0

            def unconfigured(_messages):
                nonlocal calls
                calls += 1
                raise LLMConfigurationError("missing key")

            with self.assertRaisesRegex(AIAnalysisError, "AI 服务未配置"):
                analyze_classes_with_ai(
                    root,
                    [JavaClass("A", "A", "", "A.java")],
                    [],
                    llm_callable=unconfigured,
                )
        self.assertEqual(1, calls)

    def test_null_layer_is_retried_then_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "A.java").write_text("class A {}", encoding="utf-8")
            calls = 0

            def null_layer(messages):
                nonlocal calls
                calls += 1
                payload = json.loads(messages[1]["content"])
                return {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [
                        {
                            "className": "A",
                            "layer": None,
                            "rationale": "现有依据无法唯一判断",
                        }
                    ],
                }

            with self.assertRaisesRegex(AIAnalysisError, "层级无效"):
                analyze_classes_with_ai(
                    root,
                    [JavaClass("A", "A", "", "A.java")],
                    [],
                    llm_callable=null_layer,
                )
        self.assertEqual(2, calls)

    def test_oversized_single_class_is_sent_alone_without_truncation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = "class Large {\n" + ("int value;\n" * 100) + "}\n"
            (root / "Large.java").write_text(source, encoding="utf-8")
            captured = []

            def echo(messages):
                payload = json.loads(messages[1]["content"])
                captured.extend(payload["classes"])
                return {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [
                        {
                            "className": item["className"],
                            "layer": "config",
                            "rationale": "超大配置类按包名与字段职责判断",
                        }
                        for item in payload["classes"]
                    ],
                }

            result = analyze_classes_with_ai(
                root,
                [JavaClass("Large", "Large", "", "Large.java")],
                [],
                llm_callable=echo,
                max_batch_chars=100,
                max_single_class_chars=50_000,
            )

        self.assertEqual(1, result.batch_count)
        self.assertEqual(source, captured[0]["sourceCode"])

    def test_oversized_class_is_isolated_between_neighbor_batches(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = {
                "demo.A": "class A {}\n",
                "demo.BLarge": "class BLarge {\n" + ("int value;\n" * 1800) + "}\n",
                "demo.C": "class C {}\n",
            }
            classes = []
            for qualified_name, source in sources.items():
                simple_name = qualified_name.rsplit(".", 1)[-1]
                (root / f"{simple_name}.java").write_text(source, encoding="utf-8")
                classes.append(
                    JavaClass(
                        qualified_name=qualified_name,
                        simple_name=simple_name,
                        package_name="demo",
                        source_file=f"{simple_name}.java",
                    )
                )
            batch_sizes = []

            def echo(messages):
                payload = json.loads(messages[1]["content"])
                batch_sizes.append(len(payload["classes"]))
                return {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [
                        {
                            "className": item["className"],
                            "layer": "config",
                            "rationale": "依据包名与源码职责进行分层判断",
                        }
                        for item in payload["classes"]
                    ],
                }

            result = analyze_classes_with_ai(
                root,
                classes,
                [],
                llm_callable=echo,
                max_batch_chars=10_000,
                max_single_class_chars=50_000,
            )

        self.assertEqual(3, result.batch_count)
        self.assertEqual([1, 1, 1], batch_sizes)

    def test_production_sized_config_class_is_sent_in_one_batch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (
                "package demo.config;\n"
                "public class GeneratedRegionProfileItems {\n"
                + "".join(
                    f'    private String item{index} = "value-{index}";\n'
                    for index in range(800)
                )
                + "}\n"
            )
            self.assertGreater(len(source), 30_000)
            (root / "GeneratedRegionProfileItems.java").write_text(
                source, encoding="utf-8"
            )
            captured = []

            def echo(messages):
                payload = json.loads(messages[1]["content"])
                captured.extend(payload["classes"])
                return {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [
                        {
                            "className": item["className"],
                            "layer": "config",
                            "rationale": "生成配置项容器，按包名与字段职责判断",
                        }
                        for item in payload["classes"]
                    ],
                }

            result = analyze_classes_with_ai(
                root,
                [
                    JavaClass(
                        "demo.config.GeneratedRegionProfileItems",
                        "GeneratedRegionProfileItems",
                        "demo.config",
                        "GeneratedRegionProfileItems.java",
                    )
                ],
                [],
                llm_callable=echo,
            )

        self.assertEqual(1, result.batch_count)
        self.assertEqual(
            {"demo.config.GeneratedRegionProfileItems"}, set(result.decisions)
        )
        self.assertEqual(source, captured[0]["sourceCode"])

    def test_class_beyond_hard_limit_is_not_sent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = "class Large {\n" + ("int value;\n" * 100) + "}\n"
            (root / "Large.java").write_text(source, encoding="utf-8")

            def must_not_call(_messages):
                raise AssertionError("class beyond hard limit must not be sent")

            with self.assertRaisesRegex(AIAnalysisError, "单类硬上限"):
                analyze_classes_with_ai(
                    root,
                    [JavaClass("Large", "Large", "", "Large.java")],
                    [],
                    llm_callable=must_not_call,
                    max_batch_chars=100,
                    max_single_class_chars=100,
                )

    def test_fenced_json_response_is_accepted_without_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "A.java").write_text("class A {}", encoding="utf-8")
            calls = 0

            def fenced(messages):
                nonlocal calls
                calls += 1
                payload = json.loads(messages[1]["content"])
                body = {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [
                        {
                            "className": item["className"],
                            "layer": "entry",
                            "rationale": "依据源码与依赖进行分层判断",
                        }
                        for item in payload["classes"]
                    ],
                }
                return "```json\n" + json.dumps(body, ensure_ascii=False) + "\n```"

            result = analyze_classes_with_ai(
                root,
                [JavaClass("A", "A", "", "A.java")],
                [],
                llm_callable=fenced,
            )

        self.assertEqual(1, calls)
        self.assertEqual({"A"}, set(result.decisions))

    def test_structured_llm_response_data_is_used_before_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "A.java").write_text("class A {}", encoding="utf-8")
            calls = 0

            def structured(messages):
                nonlocal calls
                calls += 1
                payload = json.loads(messages[1]["content"])
                return LLMResponse(
                    raw_content="原始响应",
                    content="not-json",
                    data={
                        "requestId": payload["requestId"],
                        "batchId": payload["batchId"],
                        "results": [
                            {
                                "className": item["className"],
                                "layer": "entry",
                                "rationale": "依据结构化数据直接采用分层结论",
                            }
                            for item in payload["classes"]
                        ],
                    },
                )

            result = analyze_classes_with_ai(
                root,
                [JavaClass("A", "A", "", "A.java")],
                [],
                llm_callable=structured,
            )

        self.assertEqual(1, calls)
        self.assertEqual({"A"}, set(result.decisions))

    def test_timeout_splits_batch_and_completes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_by_name = {
                "demo.A": "class A {}\n",
                "demo.B": "class B {}\n",
                "demo.C": "class C {}\n",
            }
            classes = []
            for qualified_name, source in source_by_name.items():
                simple_name = qualified_name.rsplit(".", 1)[-1]
                (root / f"{simple_name}.java").write_text(source, encoding="utf-8")
                classes.append(
                    JavaClass(
                        qualified_name=qualified_name,
                        simple_name=simple_name,
                        package_name="demo",
                        source_file=f"{simple_name}.java",
                    )
                )
            batches_sent: list[list[str]] = []

            def flaky(messages):
                payload = json.loads(messages[1]["content"])
                names = [item["className"] for item in payload["classes"]]
                batches_sent.append(names)
                if len(names) > 1 and len(batches_sent) == 1:
                    raise LLMRequestError("LLM 请求失败：Request timed out.")
                return {
                    "requestId": payload["requestId"],
                    "batchId": payload["batchId"],
                    "results": [
                        {
                            "className": item["className"],
                            "layer": "business",
                            "rationale": "根据源码职责进行分层判断",
                        }
                        for item in payload["classes"]
                    ],
                }

            result = analyze_classes_with_ai(
                root,
                classes,
                [],
                llm_callable=flaky,
            )

        self.assertEqual(
            [["demo.A", "demo.B", "demo.C"], ["demo.A"], ["demo.B", "demo.C"]],
            batches_sent,
        )
        self.assertEqual(set(source_by_name), set(result.decisions))
        self.assertEqual({}, result.failed_classes)

    def test_single_class_timeout_is_reported_as_failed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "A.java").write_text("class A {}", encoding="utf-8")
            calls = 0

            def timeout(_messages):
                nonlocal calls
                calls += 1
                raise LLMRequestError("LLM 请求失败：Request timed out.")

            result = analyze_classes_with_ai(
                root,
                [JavaClass("A", "A", "", "A.java")],
                [],
                llm_callable=timeout,
            )

        self.assertEqual(2, calls)
        self.assertEqual({}, result.decisions)
        self.assertEqual({"A"}, set(result.failed_classes))
        self.assertIn("timed out", result.failed_classes["A"])

    def test_source_path_cannot_escape_project_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            root.mkdir()
            outside = Path(temporary) / "Outside.java"
            outside.write_text("class Outside {}", encoding="utf-8")
            with self.assertRaisesRegex(AIAnalysisError, "越出项目根目录"):
                analyze_classes_with_ai(
                    root,
                    [JavaClass("Outside", "Outside", "", "../Outside.java")],
                    [],
                    llm_callable=lambda _messages: {},
                )


class ProjectDistillerAIInterpretationTests(unittest.TestCase):
    def test_interpretation_prompt_is_professional_and_avoids_analogies(self):
        messages = _interpretation_messages(
            request_id="professional-report",
            project_name="adapter-project",
            total_classes=1,
            layer_counts={
                "entry": 1,
                "orchestration": 0,
                "business": 0,
                "adaptation": 0,
                "downstream": 0,
                "config": 0,
                "db": 0,
            },
            review_count=0,
            class_results=[],
            nonempty_layers=["entry"],
            architecture_assessment=None,
            previous_errors=[],
        )

        system_prompt = messages[0]["content"]
        self.assertIn("专业", system_prompt)
        self.assertIn("禁止使用生活化比喻", system_prompt)
        self.assertNotIn("不熟悉 Java 的读者", system_prompt)

    def test_interpretation_uses_structured_content_and_local_counts(self):
        captured = {}

        def fake(messages):
            payload = json.loads(messages[1]["content"])
            captured.update(payload)
            return {
                "requestId": payload["requestId"],
                "overview": "这是一个职责边界清楚的接口适配项目。",
                "layerResponsibilities": [
                    {"layer": "entry", "responsibility": "负责接收外部请求并交给内部流程。"},
                    {"layer": "business", "responsibility": "负责组织核心业务处理过程。"},
                ],
                "adaptationGuidance": "adaptation 层集中处理随项目或渠道变化的适配工作。",
                "reuseGuidance": "复用时优先保留 entry 层的稳定入口结构，但仍需核对对外契约。",
            }

        markdown = generate_ai_interpretation(
            "demo",
            total_classes=3,
            layer_counts={"entry": 1, "business": 2},
            review_count=1,
            class_results=[
                {
                    "class_name": "demo.A",
                    "layer": "business",
                    "rationale": "rule reason",
                    "ai_layer": "entry",
                    "ai_rationale": "ai reason",
                    "verification_status": "已一致",
                }
            ],
            llm_callable=fake,
        )

        self.assertIn("AI 已阅读全部 3 个生产类", markdown)
        self.assertIn("entry（1 个类）", markdown)
        self.assertIn("business（2 个类）", markdown)
        self.assertIn("1 个类需要人工复核", markdown)
        self.assertEqual(
            ["entry", "business"],
            captured["verifiedFacts"]["nonemptyLayers"],
        )
        self.assertEqual(
            {
                "className": "demo.A",
                "layer": "entry",
                "rationale": "ai reason",
                "verificationStatus": "已一致",
            },
            captured["verifiedFacts"]["classResults"][0],
        )

    def test_missing_nonempty_layer_retries_then_fails(self):
        calls = 0

        def incomplete(messages):
            nonlocal calls
            calls += 1
            payload = json.loads(messages[1]["content"])
            return {
                "requestId": payload["requestId"],
                "overview": "项目结构可以从职责边界理解。",
                "layerResponsibilities": [],
                "adaptationGuidance": "adaptation 层处理随项目变化的内容。",
                "reuseGuidance": "entry 层的入口结构可作为复用候选。",
            }

        with self.assertRaisesRegex(AIAnalysisError, "2 次尝试"):
            generate_ai_interpretation(
                "demo",
                total_classes=1,
                layer_counts={"entry": 1},
                review_count=0,
                class_results=[],
                llm_callable=incomplete,
            )
        self.assertEqual(2, calls)


class ProjectDistillerArchitectureFitTests(unittest.TestCase):
    @staticmethod
    def _class_result(name="demo.ApiController"):
        return {
            "class_name": name,
            "source_file": "src/main/java/demo/ApiController.java",
            "ai_layer": "entry",
            "ai_rationale": "该类接收外部请求并调用内部流程",
            "layer": "entry",
            "rationale": "精确包名命中 controller",
            "verification_status": "高置信度",
        }

    def test_applicable_assessment_uses_local_ratios_and_full_compact_evidence(self):
        captured = {}

        def applicable(messages):
            payload = json.loads(messages[1]["content"])
            captured.update(payload)
            return {
                "requestId": payload["requestId"],
                "applicability": "适用",
                "detectedStyle": "以接口入口和外部适配为中心的分层风格",
                "rationale": "主要职责能够自然归入七层，未见明显勉强映射。",
                "evidence": ["入口类的 AI 和规则判断一致。"],
                "limitations": ["当前只基于静态源码和依赖图。"],
            }

        assessment = assess_architecture_fit(
            "demo",
            total_classes=1,
            ai_layer_counts={"entry": 1},
            rule_undetermined_count=0,
            review_count=0,
            class_results=[self._class_result()],
            llm_callable=applicable,
        )

        self.assertEqual("适用", assessment.applicability)
        self.assertEqual("", assessment.warning)
        self.assertNotIn("warning", captured)
        self.assertEqual(0.0, captured["localSummary"]["ruleUndeterminedRatio"])
        self.assertEqual(0.0, captured["localSummary"]["reviewRatio"])
        self.assertEqual(
            {
                "className": "demo.ApiController",
                "sourceFile": "src/main/java/demo/ApiController.java",
                "aiLayer": "entry",
                "aiRationale": "该类接收外部请求并调用内部流程",
                "ruleLayer": "entry",
                "ruleRationale": "精确包名命中 controller",
                "verificationStatus": "高置信度",
            },
            captured["classes"][0],
        )

    def test_not_applicable_requires_fixed_warning(self):
        def not_applicable(messages):
            payload = json.loads(messages[1]["content"])
            return {
                "requestId": payload["requestId"],
                "applicability": "不适用",
                "detectedStyle": "单体领域模型与事件处理风格",
                "rationale": "多个领域职责被勉强塞入适配层，七层语义与实际设计不符。",
                "evidence": ["入口类实际承载了领域事件处理职责。"],
                "limitations": ["静态图不能完全还原运行时事件流。"],
            }

        assessment = assess_architecture_fit(
            "demo",
            total_classes=1,
            ai_layer_counts={"entry": 1},
            rule_undetermined_count=1,
            review_count=1,
            class_results=[self._class_result()],
            llm_callable=not_applicable,
        )

        self.assertEqual("不适用", assessment.applicability)
        self.assertEqual(ARCHITECTURE_FIT_WARNING, assessment.warning)
        markdown = render_architecture_fit_markdown(assessment)
        self.assertIn("结论：不适用", markdown)
        self.assertEqual(1, markdown.count(ARCHITECTURE_FIT_WARNING))

    def test_model_cannot_override_program_owned_warning(self):
        calls = 0

        def invalid_warning(messages):
            nonlocal calls
            calls += 1
            payload = json.loads(messages[1]["content"])
            return {
                "requestId": payload["requestId"],
                "applicability": "部分适用",
                "detectedStyle": "混合分层与领域模型风格",
                "rationale": "一部分职责可以自然映射，另一部分存在勉强归类。",
                "evidence": ["规则与 AI 在部分类上持续分歧。"],
                "limitations": ["当前没有运行时调用链证据。"],
                "warning": "应该调整框架",
            }

        with self.assertRaisesRegex(AIAnalysisError, "2 次尝试"):
            assess_architecture_fit(
                "demo",
                total_classes=1,
                ai_layer_counts={"entry": 1},
                rule_undetermined_count=1,
                review_count=1,
                class_results=[self._class_result()],
                llm_callable=invalid_warning,
            )
        self.assertEqual(2, calls)


if __name__ == "__main__":
    unittest.main()
