from __future__ import annotations

import copy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient

from webapp.api import create_app
from webapp.doc_conversion import convert_doc_to_docx, find_libreoffice


class ConvertDocToDocxTests(unittest.TestCase):
    def test_non_doc_files_pass_through(self) -> None:
        path = Path("/tmp/example.docx")
        self.assertEqual(path.resolve(), convert_doc_to_docx(path))

    def test_missing_libreoffice_gives_manual_conversion_hint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "legacy.doc"
            source.write_bytes(b"legacy-doc-bytes")
            with (
                patch("webapp.doc_conversion.find_libreoffice", return_value=None),
                self.assertLogs("webapp.doc_conversion", level="ERROR") as captured,
                self.assertRaisesRegex(RuntimeError, "LibreOffice.*另存为 .docx"),
            ):
                convert_doc_to_docx(source)
            self.assertIn("未找到 LibreOffice", "\n".join(captured.output))

    def test_env_override_is_preferred(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "soffice.exe"
            binary.write_bytes(b"")
            with (
                patch.dict("os.environ", {"LIBREOFFICE_PATH": str(binary)}),
                patch(
                    "webapp.doc_conversion.shutil.which",
                    return_value="/usr/bin/soffice",
                ),
            ):
                self.assertEqual(binary, find_libreoffice())

    def test_successful_conversion_returns_generated_docx(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "legacy.doc"
            source.write_bytes(b"legacy-doc-bytes")

            def fake_run(cmd, **_kwargs):
                out_dir = Path(cmd[cmd.index("--outdir") + 1])
                (out_dir / "legacy.docx").write_bytes(b"converted-docx")
                return type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()

            with (
                patch("webapp.doc_conversion.find_libreoffice", return_value=Path("/usr/bin/soffice")),
                patch("webapp.doc_conversion.subprocess.run", side_effect=fake_run),
            ):
                converted = convert_doc_to_docx(source)

            self.assertEqual("legacy.docx", converted.name)
            self.assertEqual(b"converted-docx", converted.read_bytes())

    def test_failed_conversion_surfaces_libreoffice_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "broken.doc"
            source.write_bytes(b"broken")
            result = type("Result", (), {"returncode": 1, "stderr": "boom", "stdout": ""})()
            with (
                patch("webapp.doc_conversion.find_libreoffice", return_value=Path("/usr/bin/soffice")),
                patch("webapp.doc_conversion.subprocess.run", return_value=result),
                self.assertRaisesRegex(RuntimeError, "boom"),
            ):
                convert_doc_to_docx(source)

    def test_missing_output_after_conversion_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "empty.doc"
            source.write_bytes(b"empty")
            result = type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()
            with (
                patch("webapp.doc_conversion.find_libreoffice", return_value=Path("/usr/bin/soffice")),
                patch("webapp.doc_conversion.subprocess.run", return_value=result),
                self.assertRaisesRegex(RuntimeError, "未生成 .docx"),
            ):
                convert_doc_to_docx(source)

    def test_conversion_timeout_is_actionable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "slow.doc"
            source.write_bytes(b"slow")
            timeout = subprocess.TimeoutExpired(cmd="soffice", timeout=120)
            with (
                patch("webapp.doc_conversion.find_libreoffice", return_value=Path("/usr/bin/soffice")),
                patch("webapp.doc_conversion.subprocess.run", side_effect=timeout),
                self.assertRaisesRegex(RuntimeError, "超时"),
            ):
                convert_doc_to_docx(source)

    def test_conversion_start_failure_is_actionable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "unstartable.doc"
            source.write_bytes(b"x")
            with (
                patch("webapp.doc_conversion.find_libreoffice", return_value=Path("/usr/bin/soffice")),
                patch(
                    "webapp.doc_conversion.subprocess.run",
                    side_effect=OSError("permission denied"),
                ),
                self.assertRaisesRegex(RuntimeError, "无法启动 LibreOffice"),
            ):
                convert_doc_to_docx(source)


class ApiDocUploadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        app = create_app(
            task_database=root / "tasks.sqlite3",
            distiller_cache_root=root / "cache",
            demo_snapshot_root=None,
            load_auth_from_environment=False,
            validate_llm_configuration=False,
        )
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_doc_upload_is_converted_before_workflow_start(self) -> None:
        artifact = {
            "partialIr": {
                "irVersion": "1.0.0",
                "transactions": [
                    {
                        "transactionCode": "TX_A",
                        "transactionName": "示例查询",
                        "entryType": "HTTP",
                    }
                ],
                "fieldTables": [],
                "codeTables": [],
                "cryptography": {"globalSwitchReference": None, "policies": []},
                "communications": [],
            },
            "pendingConfirmations": [],
            "consistencyFindings": [],
            "semanticConsistencyAudit": {},
        }

        class Session:
            interrupt_payload = copy.deepcopy(artifact)

        def fake_convert(path: Path) -> Path:
            converted = path.with_suffix(".docx")
            document = Document()
            document.add_paragraph("接口文档")
            document.save(converted)
            return converted

        with (
            patch("webapp.api.load_project_env"),
            patch("webapp.api.start_agent_workflow_session", return_value=Session()) as start,
            patch("webapp.api.convert_doc_to_docx", side_effect=fake_convert) as convert,
        ):
            response = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={"document": ("legacy.doc", b"legacy-bytes", "application/msword")},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual("confirmation", response.json()["stage"])
        convert.assert_called_once()
        document_arg = start.call_args.args[0]
        self.assertEqual(".docx", Path(document_arg).suffix)

    def test_doc_upload_without_libreoffice_returns_clear_error(self) -> None:
        with (
            patch("webapp.api.load_project_env"),
            patch(
                "webapp.api.convert_doc_to_docx",
                side_effect=RuntimeError(
                    "当前环境未安装 LibreOffice，无法转换 .doc 文件。"
                    "请将文档另存为 .docx 格式后重新上传。"
                ),
            ),
        ):
            response = self.client.post(
                "/api/agent/start",
                data={"task_mode": "使用默认骨架生成新工程"},
                files={"document": ("legacy.doc", b"legacy-bytes", "application/msword")},
            )

        self.assertEqual(400, response.status_code)
        message = response.json()["detail"]["message"]
        self.assertIn("LibreOffice", message)
        self.assertIn("另存为 .docx", message)


if __name__ == "__main__":
    unittest.main()
