from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ir_engine.validator import check_compile


class Result:
    def __init__(
        self,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
    ) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class CheckCompileTests(unittest.TestCase):
    def _project(self, root: Path, count: int) -> None:
        package = root / "src" / "main" / "java" / "com" / "example" / "longpkg"
        package.mkdir(parents=True)
        for index in range(count):
            (package / f"VeryLongClassName{index:04d}.java").write_text(
                f"package com.example.longpkg; public class VeryLongClassName{index:04d} {{}}\n",
                encoding="utf-8",
            )

    def test_long_source_list_uses_javac_argfile(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self._project(project, 300)
            captured: dict[str, object] = {}

            def fake_run(command: list[str], **_kwargs: object) -> Result:
                if command[-1] == "-version":
                    return Result(stderr="javac 21.0.1")
                captured["command"] = command
                argument = command[-1]
                self.assertTrue(argument.startswith("@"))
                argfile = Path(argument[1:])
                self.assertTrue(argfile.is_file())
                captured["argfile"] = argfile.read_text(encoding="utf-8")
                return Result()

            with (
                patch("ir_engine.validator.shutil.which", return_value="javac"),
                patch(
                    "ir_engine.validator.subprocess.run",
                    side_effect=fake_run,
                ),
            ):
                report = check_compile(project)

        self.assertTrue(report["passed"])
        self.assertEqual("argfile", report["details"]["sourceListMode"])
        self.assertEqual(300, report["details"]["sourceCount"])
        self.assertIn("VeryLongClassName0000.java", captured["argfile"])
        command = captured["command"]
        self.assertIsInstance(command, list)
        self.assertLess(len(" ".join(command)), 1000)

    def test_javac_startup_error_becomes_issue(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self._project(project, 1)

            def fake_run(command: list[str], **_kwargs: object) -> Result:
                if command[-1] == "-version":
                    return Result(stderr="javac 21.0.1")
                raise OSError("[WinError 206] 文件名或扩展名太长。")

            with (
                patch("ir_engine.validator.shutil.which", return_value="javac"),
                patch(
                    "ir_engine.validator.subprocess.run",
                    side_effect=fake_run,
                ),
            ):
                report = check_compile(project)

        self.assertFalse(report["passed"])
        self.assertEqual("JAVAC_START_FAILED", report["issues"][0]["code"])
        self.assertIn("WinError 206", report["issues"][0]["error"])


if __name__ == "__main__":
    unittest.main()