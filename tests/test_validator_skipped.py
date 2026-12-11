from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ir_engine import validator


class CompileSkippedTests(unittest.TestCase):
    def test_external_dependency_without_maven_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "pom.xml").write_text(
                "<project><dependencies><dependency>"
                "<groupId>org.springframework</groupId>"
                "</dependency></dependencies></project>",
                encoding="utf-8",
            )
            package = project / "src" / "main" / "java" / "com" / "example"
            package.mkdir(parents=True)
            (package / "A.java").write_text(
                "package com.example; public class A {}",
                encoding="utf-8",
            )
            with patch(
                "ir_engine.validator.shutil.which",
                side_effect=lambda name: "javac" if name == "javac" else None,
            ):
                check = validator.check_compile(project)

        self.assertEqual("skipped", check["status"])
        self.assertFalse(check["passed"])
        self.assertIn("Maven", check["details"]["skipped"])


class ReportStatusTests(unittest.TestCase):
    def _run(self, checks):
        with tempfile.TemporaryDirectory() as directory:
            ir = Path(directory) / "ir.json"
            ir.write_text("{}", encoding="utf-8")
            project = Path(directory) / "project"
            project.mkdir()
            with (
                patch("ir_engine.validator.validate_and_load_ir", return_value={}),
                patch("ir_engine.validator.check_compile", return_value=checks[0]),
                patch("ir_engine.validator.check_business_stubs", return_value=checks[1]),
                patch("ir_engine.validator.check_key_literals", return_value=checks[2]),
                patch(
                    "ir_engine.validator.check_template_placeholders",
                    return_value=checks[3],
                ),
                patch("ir_engine.validator.check_ir_landing", return_value=checks[4]),
            ):
                return validator.validate_project(ir, project, Path("schema.json"))

    def test_all_passed_reports_passed(self) -> None:
        report = self._run(
            [
                validator._check_result("compile", "编译", [], {}),
                validator._check_result("business_stubs", "业务留桩", [], {}),
                validator._check_result("key_literals", "密钥", [], {}),
                validator._check_result("template_placeholders", "占位符", [], {}),
                validator._check_result("ir_landing", "落地", [], {}),
            ]
        )

        self.assertEqual("passed", report["status"])
        self.assertTrue(report["passed"])
        self.assertEqual(0, report["summary"]["skipped"])

    def test_skipped_check_makes_report_partial(self) -> None:
        report = self._run(
            [
                validator._check_result("compile", "编译", [], {}, skipped=True),
                validator._check_result("business_stubs", "业务留桩", [], {}),
                validator._check_result("key_literals", "密钥", [], {}),
                validator._check_result("template_placeholders", "占位符", [], {}),
                validator._check_result("ir_landing", "落地", [], {}),
            ]
        )

        self.assertEqual("partial", report["status"])
        self.assertFalse(report["passed"])
        self.assertEqual(1, report["summary"]["skipped"])
        self.assertEqual(4, report["summary"]["passed"])
        self.assertEqual(0, report["summary"]["failed"])

    def test_failure_wins_over_skipped(self) -> None:
        report = self._run(
            [
                validator._check_result("compile", "编译", [], {}, skipped=True),
                validator._check_result(
                    "business_stubs", "业务留桩", [{"code": "STUB_MISSING"}], {}
                ),
                validator._check_result("key_literals", "密钥", [], {}),
                validator._check_result("template_placeholders", "占位符", [], {}),
                validator._check_result("ir_landing", "落地", [], {}),
            ]
        )

        self.assertEqual("failed", report["status"])
        self.assertFalse(report["passed"])
        self.assertEqual(1, report["summary"]["failed"])
        self.assertEqual(1, report["summary"]["skipped"])


if __name__ == "__main__":
    unittest.main()