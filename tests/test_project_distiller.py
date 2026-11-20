from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from project_distiller.archive import ArchiveLimits, safe_extract_zip
from project_distiller.classifier import classify_classes
from project_distiller.contract_io import (
    GENERATION_BLUEPRINT_SCHEMA,
    SKELETON_TEMPLATE_SCHEMA,
    load_json,
    validate_contract,
)
from project_distiller.depends_runner import (
    inspect_primary_type,
    load_and_validate_graph,
)
from project_distiller.errors import ArchiveValidationError, DependsOutputError
from project_distiller.generation_blueprint import (
    suggest_placement_selections,
    write_generation_blueprint,
)
from project_distiller.models import (
    LAYERS,
    ClassResult,
    DependencyEdge,
    DistillationSummary,
    JavaClass,
)
from project_distiller.service import analyze_project_zip
from tests.project_distiller_fakes import DeterministicProjectDistillerLLM


class ProjectDistillerArchiveTests(unittest.TestCase):
    class _GbkZipInfo(zipfile.ZipInfo):
        """Create the legacy Windows ZIP metadata seen in real uploads."""

        def _encodeFilenameFlags(self):
            return self.filename.encode("gbk"), self.flag_bits & ~0x800

    def test_safe_extract_rejects_zip_slip(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "unsafe.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("../escaped.java", "class Escaped {}")
            with self.assertRaisesRegex(ArchiveValidationError, "不安全路径"):
                safe_extract_zip(archive, Path(temporary) / "out")

    def test_safe_extract_rejects_oversized_declared_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "large.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as output:
                output.writestr("Large.java", "x" * 32)
            with self.assertRaisesRegex(ArchiveValidationError, "解压后过大"):
                safe_extract_zip(
                    archive,
                    Path(temporary) / "out",
                    limits=ArchiveLimits(max_file_bytes=16),
                )

    def test_safe_extract_recovers_gbk_filename_without_utf8_flag(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "gbk-name.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr(self._GbkZipInfo("项目说明.md"), "中文内容")

            project_root = safe_extract_zip(archive, Path(temporary) / "out")

            extracted = project_root / "项目说明.md"
            self.assertTrue(extracted.is_file())
            self.assertEqual("中文内容", extracted.read_text(encoding="utf-8"))

    def test_safe_extract_recovers_completion_report_from_cp437_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "cp437-completion-report.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr(
                    self._GbkZipInfo("工作完成情况说明.md"),
                    "完成内容",
                )

            project_root = safe_extract_zip(archive, Path(temporary) / "out")

            extracted = project_root / "工作完成情况说明.md"
            self.assertTrue(extracted.is_file())
            self.assertEqual("完成内容", extracted.read_text(encoding="utf-8"))

    def test_safe_extract_preserves_utf8_flagged_chinese_filename(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "utf8-name.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("生成清单.md", "ok")

            project_root = safe_extract_zip(archive, Path(temporary) / "out")

            self.assertTrue((project_root / "生成清单.md").is_file())

    def test_safe_extract_repairs_confirmed_utf8_gbk_mojibake_filename(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "mojibake-name.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("宸ヤ綔瀹屾垚鎯呭喌璇存槑.md", "完成内容")

            project_root = safe_extract_zip(archive, Path(temporary) / "out")

            canonical = project_root / "工作完成情况说明.md"
            self.assertTrue(canonical.is_file())
            self.assertEqual("完成内容", canonical.read_text(encoding="utf-8"))
            self.assertFalse((project_root / "宸ヤ綔瀹屾垚鎯呭喌璇存槑.md").exists())

    def test_safe_extract_repairs_confirmed_cp437_utf8_mojibake_literal(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "cp437-utf8-mojibake-name.zip"
            mojibake = "σ╖ÑΣ╜£σ«îµêÉµâàσå╡Φ»┤µÿÄ.md"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr(mojibake, "完成内容")

            project_root = safe_extract_zip(archive, Path(temporary) / "out")

            canonical = project_root / "工作完成情况说明.md"
            self.assertTrue(canonical.is_file())
            self.assertEqual("完成内容", canonical.read_text(encoding="utf-8"))
            self.assertFalse((project_root / mojibake).exists())

    def test_safe_extract_rejects_mojibake_alias_collision(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "duplicate-name.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("工作完成情况说明.md", "canonical")
                output.writestr("宸ヤ綔瀹屾垚鎯呭喌璇存槑.md", "mojibake")

            with self.assertRaisesRegex(ArchiveValidationError, "重复路径"):
                safe_extract_zip(archive, Path(temporary) / "out")

    def test_safe_extract_rechecks_traversal_for_recovered_gbk_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "gbk-slip.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr(
                    self._GbkZipInfo("资料/../escaped.java"),
                    "class Escaped {}",
                )

            with self.assertRaisesRegex(ArchiveValidationError, "不安全路径"):
                safe_extract_zip(archive, Path(temporary) / "out")


class ProjectDistillerClassifierTests(unittest.TestCase):
    def test_priority_order_and_same_stage_tie(self):
        classes = [
            JavaClass(
                "demo.manager.OverrideController",
                "OverrideController",
                "demo.manager",
                "OverrideController.java",
                ("org.springframework.web.bind.annotation.RestController",),
            ),
            JavaClass(
                "demo.config.RemoteClient",
                "RemoteClient",
                "demo.config",
                "RemoteClient.java",
            ),
            JavaClass(
                "demo.business.adapter.MixedThing",
                "MixedThing",
                "demo.business.adapter",
                "MixedThing.java",
            ),
        ]

        by_name = {item.class_name: item for item in classify_classes(classes, [])}
        self.assertEqual("entry", by_name["demo.manager.OverrideController"].layer)
        self.assertEqual("显式注解", by_name["demo.manager.OverrideController"].rule_stage)
        self.assertEqual("config", by_name["demo.config.RemoteClient"].layer)
        self.assertEqual("精确包名", by_name["demo.config.RemoteClient"].rule_stage)
        self.assertIsNone(by_name["demo.business.adapter.MixedThing"].layer)
        self.assertEqual("无法判断", by_name["demo.business.adapter.MixedThing"].confidence_status)

    def test_dependency_peripheral_evidence_stays_undetermined(self):
        classes = [
            JavaClass("demo.entry.Api", "Api", "demo.entry", "Api.java"),
            JavaClass("demo.Opaque", "Opaque", "demo", "Opaque.java"),
        ]
        edges = [DependencyEdge("demo.entry.Api", "demo.Opaque", ("Call",))]
        by_name = {item.class_name: item for item in classify_classes(classes, edges)}
        self.assertIsNone(by_name["demo.Opaque"].layer)
        self.assertIn("无法区分", by_name["demo.Opaque"].rationale)

    def test_annotation_import_is_kept_for_mapper_disambiguation(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "OrderMapper.java"
            source.write_text(
                "package demo;\n"
                "import org.mapstruct.Mapper;\n"
                "@Mapper\n"
                "public interface OrderMapper {}\n",
                encoding="utf-8",
            )
            package_name, type_name, annotations = inspect_primary_type(source)
        self.assertEqual("demo", package_name)
        self.assertEqual("OrderMapper", type_name)
        self.assertEqual(("org.mapstruct.Mapper",), annotations)
        result = classify_classes(
            [JavaClass("demo.OrderMapper", "OrderMapper", "demo", "OrderMapper.java", annotations)],
            [],
        )[0]
        self.assertEqual("adaptation", result.layer)
        self.assertEqual("显式注解", result.rule_stage)

    def test_annotations_are_grouped_by_artifact_role(self):
        from project_distiller.template_extractor import _extract_common_annotations

        classes = [
            JavaClass(
                "demo.entry.OrderController",
                "OrderController",
                "demo.entry",
                "OrderController.java",
                ("org.springframework.web.bind.annotation.RestController",),
            ),
            JavaClass(
                "demo.in.OrderRequest",
                "OrderRequest",
                "demo.in",
                "OrderRequest.java",
                ("com.fasterxml.jackson.annotation.JsonIgnoreProperties",),
            ),
            JavaClass(
                "demo.config.App",
                "App",
                "demo.config",
                "App.java",
                ("org.springframework.boot.autoconfigure.SpringBootApplication",),
            ),
            JavaClass(
                "demo.config.Helper",
                "Helper",
                "demo.config",
                "Helper.java",
                ("org.springframework.boot.autoconfigure.SpringBootApplication",),
            ),
        ]

        by_role = {
            item["artifactRole"]: item["annotations"]
            for item in _extract_common_annotations(classes)
        }

        self.assertEqual(
            ["org.springframework.web.bind.annotation.RestController"],
            by_role["ENTRY_CONTROLLER"],
        )
        self.assertEqual(
            ["com.fasterxml.jackson.annotation.JsonIgnoreProperties"],
            by_role["REQUEST_DTO"],
        )
        self.assertEqual(
            ["org.springframework.boot.autoconfigure.SpringBootApplication"],
            by_role["SHARED_COMPONENT"],
        )


class DependsOutputValidationTests(unittest.TestCase):
    def test_empty_variables_are_not_accepted_as_a_successful_graph(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "empty.json"
            path.write_text(
                json.dumps(
                    {
                        "schemaVersion": "1.0",
                        "variables": [],
                        "cells": [],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(DependsOutputError, "没有节点"):
                load_and_validate_graph(path, "file")

    def test_isolated_node_graph_is_valid(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "isolated.json"
            path.write_text(
                json.dumps(
                    {
                        "schemaVersion": "1.0",
                        "variables": ["demo/A.java"],
                        "cells": [],
                    }
                ),
                encoding="utf-8",
            )
            graph = load_and_validate_graph(path, "file")
            self.assertEqual([], graph["cells"])


class ProjectDistillerEndToEndTests(unittest.TestCase):
    def test_real_gjjadapter_archive_generates_ai_review_and_downloads(self):
        project = ROOT / "GjjAdapter/gjjadapter-three-module-skeleton"
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "gjjadapter-three-module-skeleton.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
                for source in sorted(project.rglob("*")):
                    relative = source.relative_to(project)
                    if not source.is_file() or "target" in relative.parts:
                        continue
                    output.write(
                        source,
                        (Path(project.name) / relative).as_posix(),
                    )

            fake_llm = DeterministicProjectDistillerLLM()
            report = analyze_project_zip(
                archive,
                output_root=Path(temporary) / "runs",
                llm_callable=fake_llm,
            )

            self.assertEqual(71, report.summary.total_classes)

            # The original rule-only API remains stable for non-web callers.
            self.assertEqual(71, len(report.table_rows()))
            self.assertEqual(1.0, report.depends_metadata["source_coverage"])
            self.assertEqual(1.0, report.depends_metadata["production_type_coverage"])
            self.assertEqual(
                71,
                sum(item.layer is not None for item in report.classes)
                + report.summary.undetermined_classes,
            )
            self.assertTrue(all(len(row) == 5 for row in report.table_rows()))
            self.assertTrue(
                all(
                    row[1]
                    in {
                        "entry",
                        "orchestration",
                        "business",
                        "adaptation",
                        "downstream",
                        "config",
                        "db",
                        "无法判断",
                    }
                    for row in report.table_rows()
                )
            )
            self.assertTrue(all(row[2] for row in report.table_rows()))
            self.assertTrue(all(row[3] in {"确定", "无法判断"} for row in report.table_rows()))
            comparison_labels = {row[4] for row in report.table_rows()}
            self.assertNotIn("未提供", comparison_labels)
            self.assertIn("人工表未标注", comparison_labels)
            self.assertIn("人工表存在冲突", comparison_labels)

            # The AI-first web rows contain an independent AI decision, the
            # unchanged rule decision, and the explicit cross-check outcome.
            ai_review_rows = report.ai_review_rows()
            self.assertEqual(71, len(ai_review_rows))
            self.assertTrue(all(len(row) == 5 for row in ai_review_rows))
            self.assertTrue(
                all(
                    any(row[1].startswith(f"{layer}：") for layer in report.summary.layer_counts)
                    for row in ai_review_rows
                )
            )
            self.assertTrue(all(row[2] for row in ai_review_rows))
            verification_statuses = [row[3] for row in ai_review_rows]
            self.assertEqual(
                {"高置信度", "存在分歧，建议人工复核"},
                set(verification_statuses),
            )
            self.assertEqual(
                verification_statuses.count("高置信度"),
                report.summary.high_confidence_classes,
            )
            self.assertEqual(
                verification_statuses.count("存在分歧，建议人工复核"),
                report.summary.review_classes,
            )
            self.assertEqual(
                report.summary.total_classes,
                report.summary.high_confidence_classes + report.summary.review_classes,
            )
            self.assertAlmostEqual(
                report.summary.review_classes / report.summary.total_classes,
                report.summary.review_ratio,
            )
            self.assertEqual(
                report.summary.total_classes,
                sum(report.summary.layer_counts.values()),
            )

            self.assertEqual(1, len(fake_llm.interpretation_payloads))
            self.assertGreater(len(fake_llm.classification_payloads), 1)
            sent_classes = [
                item
                for payload in fake_llm.classification_payloads
                for item in payload["classes"]
            ]
            self.assertEqual(71, len(sent_classes))
            self.assertTrue(all(item["sourceCode"].strip() for item in sent_classes))
            self.assertIn("AI 已阅读全部 71 个生产类", report.ai_interpretation)
            self.assertIn("adaptation 层集中承载", report.ai_interpretation)
            self.assertEqual(
                {
                    "engine",
                    "model",
                    "analyzed_classes",
                    "classification_batches",
                    "interpretation_calls",
                    "complete_class_coverage",
                },
                set(report.ai_metadata),
            )
            self.assertEqual(71, report.ai_metadata["analyzed_classes"])
            self.assertEqual(
                len(fake_llm.classification_payloads),
                report.ai_metadata["classification_batches"],
            )
            self.assertEqual(1, report.ai_metadata["interpretation_calls"])
            self.assertTrue(report.ai_metadata["complete_class_coverage"])

            self.assertTrue(Path(report.markdown_path or "").is_file())
            self.assertTrue(Path(report.json_path or "").is_file())
            self.assertTrue(Path(report.template_path or "").is_file())
            markdown_report = Path(report.markdown_path or "").read_text(encoding="utf-8")
            self.assertIn("AI 骨架解读", markdown_report)
            self.assertIn("交叉核验汇总", markdown_report)
            self.assertIn("AI 初步层级", markdown_report)
            self.assertIn("规则核验层级", markdown_report)
            self.assertIn("人工标注对照", markdown_report)
            self.assertIn("AI 运行元数据", markdown_report)
            json_report = json.loads(Path(report.json_path or "").read_text(encoding="utf-8"))
            self.assertEqual(71, json_report["summary"]["total_classes"])
            self.assertEqual("2.0", json_report["schema_version"])
            self.assertEqual(
                report.summary.high_confidence_classes,
                json_report["summary"]["high_confidence_classes"],
            )
            self.assertEqual(
                report.summary.review_classes,
                json_report["summary"]["review_classes"],
            )
            self.assertEqual(report.ai_interpretation, json_report["ai_interpretation"])
            self.assertEqual(report.ai_metadata, json_report["ai_metadata"])
            self.assertEqual(
                {
                    "class_name",
                    "layer",
                    "rationale",
                    "confidence_status",
                    "human_annotation",
                    "source_file",
                    "rule_stage",
                    "ai_layer",
                    "ai_rationale",
                    "verification_status",
                },
                set(json_report["classes"][0]),
            )

            template_path = Path(report.template_path or "")
            template = load_json(template_path)
            validate_contract(template, SKELETON_TEMPLATE_SCHEMA)
            self.assertEqual("1.0", template["templateVersion"])
            self.assertEqual("MAVEN", template["build"]["system"])
            self.assertEqual("pom", template["build"]["packaging"])
            self.assertEqual("1.8", template["build"]["javaVersion"])
            self.assertEqual("com.example.gjjadapter", template["basePackage"]["value"])
            self.assertEqual("gjjadapter", template["modulePrefix"]["value"])
            self.assertEqual(71, template["source"]["productionJavaSourceFiles"])
            self.assertEqual(
                [
                    ("api", "gjjadapter-service-api"),
                    ("db", "gjjadapter-db"),
                    ("impl", "gjjadapter-service-impl"),
                ],
                [(item["key"], item["artifactId"]) for item in template["modules"]],
            )
            impl_module = next(item for item in template["modules"] if item["key"] == "impl")
            self.assertEqual(
                {"gjjadapter-service-api", "gjjadapter-db"},
                {item["artifactId"] for item in impl_module["dependencies"]},
            )

            layers = {item["layer"]: item for item in template["layers"]}
            self.assertEqual(set(LAYERS), set(layers))
            self.assertEqual(
                "com.example.gjjadapter.impl",
                layers["orchestration"]["preferredGenerationPackage"],
            )
            self.assertEqual(
                "com.example.gjjadapter.manager",
                layers["business"]["preferredGenerationPackage"],
            )
            self.assertEqual(
                "com.example.gjjadapter.utils",
                layers["adaptation"]["preferredGenerationPackage"],
            )
            self.assertEqual(
                "com.example.gjjadapter.esb",
                layers["downstream"]["preferredGenerationPackage"],
            )
            self.assertEqual(
                {"com.example.gjjadapter.db2.mapper", "com.example.gjjadapter.db2.model"},
                {item["package"] for item in layers["db"]["packageRoots"]},
            )

            naming = {item["artifactRole"]: item for item in template["namingConventions"]}
            self.assertEqual("{ClassBase}Controller", naming["ENTRY_CONTROLLER"]["pattern"])
            self.assertEqual("{ClassBase}InteractImpl", naming["ORCHESTRATION"]["pattern"])
            self.assertEqual("{ClassBase}Manager", naming["BUSINESS_MANAGER"]["pattern"])
            self.assertEqual([], template["commonAnnotations"])
            self.assertEqual(7, len(template["resourcePlacements"]))
            self.assertIn(
                "gjjadapter-db/src/main/resources/com/example/gjjadapter/db2/mapper/AdapterRecordMapper.xml",
                {item["pathPattern"] for item in template["resourcePlacements"]},
            )
            self.assertTrue(
                {
                    "AbstractInteractTemplate",
                    "AbstractBizManager",
                    "DownstreamClient",
                    "FieldMappingAdapter",
                    "MessageCodec",
                    "CryptoProvider",
                    "RegionProfileRegistry",
                    "AdapterRecordMapper",
                }.issubset({item["name"] for item in template["extensionPoints"]})
            )
            self.assertIn(
                ("**/src/main/java/**/*Manager.java", "AST_MERGE_REQUIRED"),
                {
                    (item["pathPattern"], item["policy"])
                    for item in template["protectedPaths"]
                },
            )
            self.assertEqual("NEEDS_CONFIRMATION", template["readiness"]["status"])
            self.assertTrue(template["unresolved"])

            suggested = {
                item["artifactRole"]: (item["module"], item["package"])
                for item in suggest_placement_selections(template)
            }
            self.assertEqual(
                ("gjjadapter-service-api", "com.example.gjjadapter.api"),
                suggested["API_CONTRACT"],
            )
            self.assertEqual(
                ("gjjadapter-service-api", "com.example.gjjadapter.in"),
                suggested["REQUEST_DTO"],
            )
            self.assertEqual(
                ("gjjadapter-service-api", "com.example.gjjadapter.out"),
                suggested["RESPONSE_DTO"],
            )
            self.assertEqual(
                ("gjjadapter-service-impl", "com.example.gjjadapter.controller"),
                suggested["ENTRY_CONTROLLER"],
            )
            self.assertEqual(
                ("gjjadapter-service-impl", "com.example.gjjadapter.impl"),
                suggested["ORCHESTRATION"],
            )
            self.assertEqual(
                ("gjjadapter-service-impl", "com.example.gjjadapter.manager"),
                suggested["BUSINESS_MANAGER"],
            )

            blueprint_path = Path(temporary) / "generation-blueprint.v1.json"
            write_generation_blueprint(
                confirmed_ir_path=ROOT / "ir/example-ir.json",
                skeleton_template_path=template_path,
                placement_selections=_gjjadapter_placements(),
                output_path=blueprint_path,
            )
            blueprint = load_json(blueprint_path)
            validate_contract(blueprint, GENERATION_BLUEPRINT_SCHEMA)
            self.assertEqual("1.0", blueprint["blueprintVersion"])
            self.assertEqual("NEEDS_CONFIRMATION", blueprint["readiness"]["status"])
            self.assertEqual(3, blueprint["readiness"]["unresolvedCount"])
            self.assertTrue(
                any(
                    "骨架模板尚未就绪" in reason
                    for reason in blueprint["readiness"]["reasons"]
                )
            )
            self.assertEqual(7, len(blueprint["artifacts"]))
            artifact_by_role = {
                item["artifactRole"]: item for item in blueprint["artifacts"]
            }
            self.assertEqual(
                "gjjadapter-service-impl/src/main/java/com/example/gjjadapter/impl/ExampleQueryInteractImpl.java",
                artifact_by_role["ORCHESTRATION"]["outputPath"],
            )
            self.assertEqual(
                ["com.example.gjjadapter.api.ExampleQueryApi"],
                artifact_by_role["ORCHESTRATION"]["implements"],
            )
            self.assertEqual(
                "com.example.gjjadapter.manager.AbstractBizManager"
                "<ExampleQueryRequest, ExampleQueryResponse, ExampleQueryContext>",
                artifact_by_role["BUSINESS_MANAGER"]["extends"],
            )


def _gjjadapter_placements() -> list[dict[str, str]]:
    return [
        {
            "artifactRole": "API_CONTRACT",
            "layer": "entry",
            "module": "gjjadapter-service-api",
            "package": "com.example.gjjadapter.api",
            "confirmationStatus": "CONFIRMED",
        },
        {
            "artifactRole": "REQUEST_DTO",
            "layer": "entry",
            "module": "gjjadapter-service-api",
            "package": "com.example.gjjadapter.in",
            "confirmationStatus": "CONFIRMED",
        },
        {
            "artifactRole": "RESPONSE_DTO",
            "layer": "entry",
            "module": "gjjadapter-service-api",
            "package": "com.example.gjjadapter.out",
            "confirmationStatus": "CONFIRMED",
        },
        {
            "artifactRole": "ENTRY_CONTROLLER",
            "layer": "entry",
            "module": "gjjadapter-service-impl",
            "package": "com.example.gjjadapter.controller",
            "confirmationStatus": "CONFIRMED",
        },
        {
            "artifactRole": "ORCHESTRATION",
            "layer": "orchestration",
            "module": "gjjadapter-service-impl",
            "package": "com.example.gjjadapter.impl",
            "confirmationStatus": "CONFIRMED",
        },
        {
            "artifactRole": "BUSINESS_MANAGER",
            "layer": "business",
            "module": "gjjadapter-service-impl",
            "package": "com.example.gjjadapter.manager",
            "confirmationStatus": "CONFIRMED",
        },
        {
            "artifactRole": "BUSINESS_CONTEXT",
            "layer": "business",
            "module": "gjjadapter-service-impl",
            "package": "com.example.gjjadapter.manager",
            "confirmationStatus": "CONFIRMED",
        },
    ]


class DistillerDegradationTests(unittest.TestCase):
    def test_degraded_ai_analysis_marks_every_class(self):
        from project_distiller.service import _degraded_ai_analysis

        classes = [
            JavaClass(
                qualified_name="demo.A",
                simple_name="A",
                package_name="demo",
                source_file="A.java",
            )
        ]

        result = _degraded_ai_analysis(classes, RuntimeError("boom"))

        self.assertEqual({}, result.decisions)
        self.assertEqual(0, result.batch_count)
        self.assertEqual({"demo.A"}, set(result.failed_classes))
        self.assertTrue(
            result.failed_classes["demo.A"].startswith("AI 分析不可用"),
            result.failed_classes,
        )

    def test_degraded_interpretation_keeps_local_counts(self):
        from project_distiller.service import _degraded_interpretation

        summary = DistillationSummary(
            total_classes=7,
            layer_counts={},
            undetermined_classes=0,
            undetermined_ratio=0.0,
            high_confidence_classes=5,
            review_classes=2,
            review_ratio=2 / 7,
        )

        text = _degraded_interpretation(summary, "boom")

        self.assertIn("7 个生产类", text)
        self.assertIn("5 个为高置信度", text)
        self.assertIn("2 个建议人工复核", text)
        self.assertIn("boom", text)

    def test_merge_marks_ai_service_unavailable(self):
        from project_distiller.service import (
            _degraded_ai_analysis,
            _merge_layer_results,
        )

        classes = [
            JavaClass(
                qualified_name="demo.A",
                simple_name="A",
                package_name="demo",
                source_file="A.java",
            )
        ]
        rule = ClassResult(
            class_name="demo.A",
            layer="business",
            rationale="规则核验层级",
            confidence_status="高置信度",
            human_annotation="未提供",
            source_file="A.java",
        )

        merged = _merge_layer_results(
            [rule], _degraded_ai_analysis(classes, RuntimeError("boom"))
        )

        self.assertEqual(1, len(merged))
        self.assertEqual("business", merged[0].ai_layer)
        self.assertEqual("AI 未分析（服务不可用）", merged[0].verification_status)
        self.assertIn("AI 分析不可用", merged[0].ai_rationale)


if __name__ == "__main__":
    unittest.main()
