"""托管/用户区隔离、分层生成、profile 与模板覆写的测试（不依赖 javac）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import (
    DEFAULT_PROFILE_NAME,
    SCAFFOLD_MANIFEST,
    emit_project,
    generate_project,
    scaffold_project,
    upgrade_project,
)
from ir_engine.managed import (
    IgnoreRules,
    ProjectWriter,
    merge_managed,
    strip_anchor_lines,
)
from ir_engine.templating import TemplateEngine, TemplateNotFoundError

ROOT = Path(__file__).resolve().parents[1]
IR_PATH = ROOT / "ir" / "example-ir.json"


def project_bytes(project: Path) -> dict[str, bytes]:
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in sorted(project.rglob("*"))
        if path.is_file()
    }


class IgnoreRulesTests(unittest.TestCase):
    def test_basename_path_and_negation_rules(self) -> None:
        rules = IgnoreRules.parse(
            [
                "# comment",
                "Manual.java",
                "src/main/custom/**",
                "!src/main/custom/Keep.java",
            ]
        )
        self.assertTrue(rules.matches("a/b/Manual.java"))
        self.assertTrue(rules.matches("src/main/custom/x/y.txt"))
        self.assertFalse(rules.matches("src/main/custom/Keep.java"))
        self.assertFalse(rules.matches("src/other/Manual.txt"))

    def test_backslash_paths_normalized(self) -> None:
        rules = IgnoreRules.parse(["**/Manual.java"])
        self.assertTrue(rules.matches(r"a\b\Manual.java"))


class ManagedMergeTests(unittest.TestCase):
    GENERATED = (
        "class T {\n"
        "    void m() {\n"
        "        // ir-engine:managed:start business-stub\n"
        "        // TODO(人工业务)\n"
        "        // ir-engine:managed:end\n"
        "    }\n"
        "}\n"
    )

    def test_self_merge_is_byte_stable(self) -> None:
        self.assertEqual(
            merge_managed(self.GENERATED, self.GENERATED), self.GENERATED
        )

    def test_user_body_inside_region_is_preserved(self) -> None:
        existing = self.GENERATED.replace(
            "        // TODO(人工业务)\n",
            "        // TODO(人工业务)\n        int keep = 42;\n",
        )
        merged = merge_managed(existing, self.GENERATED)
        self.assertIn("int keep = 42;", merged)
        self.assertIn("// ir-engine:managed:end", merged)
        self.assertIn("// ir-engine:managed:start business-stub", merged)

    def test_generated_structure_changes_win_outside_region(self) -> None:
        existing = self.GENERATED.replace("class T {", "class Renamed {")
        regenerated = self.GENERATED.replace("class T {", "class T2 {")
        merged = merge_managed(existing, regenerated)
        self.assertIn("class T2 {", merged)
        self.assertNotIn("class Renamed {", merged)

    def test_missing_anchors_means_generated_wins(self) -> None:
        self.assertEqual(merge_managed("USER FULL FILE\n", self.GENERATED), self.GENERATED)

    def test_strip_anchor_lines_for_validator(self) -> None:
        stripped = strip_anchor_lines(self.GENERATED)
        self.assertNotIn("ir-engine:managed", stripped)
        self.assertIn("// TODO(人工业务)", stripped)


class ProjectWriterTests(unittest.TestCase):
    def test_write_ignore_merge_statuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules = IgnoreRules.parse(["blocked.txt"])
            writer = ProjectWriter(root, rules)
            writer.write(root / "blocked.txt", "x")
            target = root / "Managed.java"
            target.write_text(self_like_anchor_file("old user code"), encoding="utf-8")
            merged = writer.write(
                target, self_like_anchor_file("fresh stub"), merge=True
            )
            self.assertEqual(writer.skipped_paths, ["blocked.txt"])
            self.assertEqual(merged.status, "merged")
            text = target.read_text(encoding="utf-8")
            self.assertIn("old user code", text)
            self.assertFalse((root / "blocked.txt").exists())

    def test_ignored_write_does_not_create_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            writer = ProjectWriter(root, IgnoreRules.parse(["x/**"]))
            writer.write(root / "x" / "y.txt", "data")
            self.assertFalse((root / "x" / "y.txt").exists())


def self_like_anchor_file(body: str) -> str:
    return (
        "class M {\n"
        "    void m() {\n"
        "        // ir-engine:managed:start business-stub\n"
        f"        {body}\n"
        "        // ir-engine:managed:end\n"
        "    }\n"
        "}\n"
    )


class PhaseSeparationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scaffold_is_idempotent_and_emit_needs_scaffold(self) -> None:
        project = self.tmp / "p"
        first = scaffold_project(IR_PATH, project)
        self.assertTrue((project / SCAFFOLD_MANIFEST).is_file())
        self.assertFalse((project / "generation-manifest.json").exists())
        scaffold_project(IR_PATH, project)
        second = json.loads(
            (project / SCAFFOLD_MANIFEST).read_text(encoding="utf-8")
        )
        self.assertEqual(second, first)
        bare = self.tmp / "bare"
        with self.assertRaises(FileNotFoundError):
            emit_project(IR_PATH, bare)

    def test_plain_profile_byte_deterministic_across_dirs(self) -> None:
        a = self.tmp / "a"
        b = self.tmp / "b"
        m1 = generate_project(IR_PATH, a)
        generate_project(IR_PATH, b)
        self.assertEqual(m1["emitterProfile"], DEFAULT_PROFILE_NAME)
        self.assertEqual(project_bytes(a), project_bytes(b))

    def test_reemit_preserves_managed_region_user_code(self) -> None:
        project = self.tmp / "p"
        generate_project(IR_PATH, project)
        manager = next(project.rglob("ExampleQueryManager.java"))
        source = manager.read_text(encoding="utf-8")
        manager.write_text(
            source.replace(
                "        // TODO(人工业务)\n",
                "        // TODO(人工业务)\n"
                "        String txCode = context.getRequest().getTxCode();\n",
            ),
            encoding="utf-8",
        )
        generate_project(IR_PATH, project, clean=True)
        regenerated = manager.read_text(encoding="utf-8")
        self.assertIn("String txCode = context.getRequest().getTxCode();", regenerated)
        self.assertIn("// ir-engine:managed:end", regenerated)

    def test_ignore_rules_skip_and_protect_files(self) -> None:
        project = self.tmp / "p"
        generate_project(IR_PATH, project)
        manager = next(project.rglob("ExampleQueryManager.java"))
        relative = manager.relative_to(project).as_posix()
        ignore = project / ".ir-engine-ignore"
        ignore.write_text(
            ignore.read_text(encoding="utf-8") + relative + "\n", encoding="utf-8"
        )
        manager.write_text("USER ZONE CONTENT", encoding="utf-8")
        manifest = generate_project(IR_PATH, project, clean=True)
        self.assertEqual(manifest["skippedFiles"], [relative])
        self.assertNotIn(relative, manifest["files"])
        self.assertEqual(
            manager.read_text(encoding="utf-8"), "USER ZONE CONTENT"
        )

    def test_orphan_from_previous_manifest_is_removed(self) -> None:
        project = self.tmp / "p"
        generate_project(IR_PATH, project)
        stale = project / (
            "gjjadapter-service-impl/src/main/java/com/example/gjjadapter/"
            "business/OldTxManager.java"
        )
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("stale", encoding="utf-8")
        manifest_path = project / "generation-manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["files"][stale.relative_to(project).as_posix()] = "deadbeef"
        manifest_path.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        generate_project(IR_PATH, project, clean=True)
        self.assertFalse(stale.exists())

    def test_profile_mismatch_against_scaffold_is_rejected(self) -> None:
        project = self.tmp / "p"
        generate_project(IR_PATH, project)
        with self.assertRaises(ValueError):
            emit_project(IR_PATH, project, profile="spring-boot")

    def test_post_processor_callable_is_recorded(self) -> None:
        project = self.tmp / "p"
        touched: list[int] = []

        def hook(project_dir: Path, java_paths: list[Path]) -> None:
            touched.append(len(java_paths))

        manifest = generate_project(IR_PATH, project, post_processor=hook)
        self.assertEqual(len(touched), 1)
        self.assertGreater(touched[0], 0)
        self.assertTrue(manifest["postProcess"]["applied"])

    def test_missing_formatter_executable_is_skipped_not_fatal(self) -> None:
        project = self.tmp / "p"
        manifest = generate_project(
            IR_PATH,
            project,
            formatter_argv=["definitely-not-a-real-formatter-xyz", "-q"],
        )
        self.assertFalse(manifest["postProcess"]["applied"])
        self.assertIn("not found", manifest["postProcess"]["reason"])

    def test_template_pack_migration_is_recorded_once(self) -> None:
        project = self.tmp / "p"
        generate_project(IR_PATH, project)
        manifest_path = project / "generation-manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["templatePackVersion"] = "0"
        manifest_path.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        migrated = emit_project(IR_PATH, project)
        self.assertEqual(
            migrated["templatePackMigration"], {"from": "0", "to": "2"}
        )
        replayed = emit_project(IR_PATH, project)
        self.assertIsNone(replayed["templatePackMigration"])


class SpringBootProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_spring_artifacts_and_determinism(self) -> None:
        project = self.tmp / "sp"
        manifest = generate_project(IR_PATH, project, profile="spring-boot")
        self.assertEqual(manifest["emitterProfile"], "spring-boot")

        dto = next(project.rglob("ExampleQueryRequest.java")).read_text("utf-8")
        self.assertIn("@JsonIgnoreProperties(ignoreUnknown = true)", dto)
        self.assertIn(
            '@JsonProperty(value = "requestSerialNo", required = true)', dto
        )
        # Jinja2 不得 HTML 转义 Java 引号
        self.assertNotIn("&#34;", dto)

        controller = next(project.rglob("ExampleQueryController.java")).read_text(
            "utf-8"
        )
        self.assertIn("@RestController", controller)
        self.assertIn(
            '@PostMapping(value = "/api/example-query", consumes = "application/json")',
            controller,
        )
        # 加解密由传输层 CryptoMessageAdvice 处理，控制器以原始报文进出。
        self.assertIn("@RequestBody String rawBody", controller)
        self.assertNotIn("decrypt(", controller)

        root_pom = (project / "pom.xml").read_text("utf-8")
        self.assertIn("jackson-bom", root_pom)
        self.assertIn("spring-framework-bom", root_pom)
        modules = manifest["modules"]
        impl_pom = (project / modules["impl"] / "pom.xml").read_text("utf-8")
        self.assertIn("spring-web", impl_pom)
        api_pom = (project / modules["api"] / "pom.xml").read_text("utf-8")
        self.assertIn("jackson-annotations", api_pom)

        second = self.tmp / "sp2"
        generate_project(IR_PATH, second, profile="spring-boot")
        self.assertEqual(project_bytes(project), project_bytes(second))

    def test_upgrade_reports_changes_and_is_stable_then_idempotent(self) -> None:
        project = self.tmp / "sp"
        generate_project(IR_PATH, project)
        first = upgrade_project(IR_PATH, project)["upgrade"]
        self.assertEqual(first["modified"], [])
        self.assertNotEqual(first["unchanged"], [])

        manager = next(project.rglob("ExampleQueryManager.java"))
        source = manager.read_text(encoding="utf-8")
        manager.write_text(
            source.replace(
                "        // TODO(人工业务)\n",
                "        // TODO(人工业务)\n        int filled = 1;\n",
            ),
            encoding="utf-8",
        )
        changed = upgrade_project(IR_PATH, project)["upgrade"]
        # 人工改动会改变代码行数统计，测试报告随之刷新。
        self.assertEqual(
            set(changed["modified"]),
            {manager.relative_to(project).as_posix(), "TEST-REPORT.md"},
        )
        stable = upgrade_project(IR_PATH, project)["upgrade"]
        self.assertEqual(stable["modified"], [])


class TemplateEngineTests(unittest.TestCase):
    def test_override_directory_shadows_builtin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            override = Path(tmp) / "overrides"
            override.mkdir()
            (override / "root-pom.xml.tpl").write_text(
                "<!-- ${artifact_id} -->\n", encoding="utf-8"
            )
            engine = TemplateEngine(override_dirs=[override])
            rendered = engine.render(
                "root-pom.xml.tpl", {"artifact_id": "demo"}
            )
            self.assertEqual(rendered.strip(), "<!-- demo -->")

    def test_unknown_template_raises(self) -> None:
        engine = TemplateEngine()
        with self.assertRaises(TemplateNotFoundError):
            engine.resolve("does-not-exist.tpl")


if __name__ == "__main__":
    unittest.main()
