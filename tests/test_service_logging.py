import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import generate_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_IR = ROOT / "ir" / "example-ir.json"


class ServiceLoggingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="service-logging-")
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def generate(self) -> Path:
        project = self.root / "project"
        generate_project(EXAMPLE_IR, project, profile="spring-boot")
        return project

    def test_interact_logs_input_output_and_handles_service_errors(self) -> None:
        project = self.generate()
        interact = next(project.rglob("ExampleQueryInteractImpl.java"))
        source = interact.read_text(encoding="utf-8")

        self.assertIn("import com.example.gjjadapter.excep.BusinessException;", source)
        self.assertIn("import com.example.gjjadapter.excep.ErrorCode;", source)
        self.assertIn("import com.example.gjjadapter.utils.SensitiveLog;", source)
        self.assertIn("@Override", source)
        self.assertIn('private static final String TRANSACTION_CODE = "TX_A"', source)
        self.assertIn("service input transaction={} request={}", source)
        self.assertIn("service output transaction={} durationMs={} response={}", source)
        self.assertIn("SensitiveLog.json(request)", source)
        self.assertIn("SensitiveLog.json(response)", source)
        self.assertIn("catch (BusinessException error)", source)
        self.assertIn("catch (Exception error)", source)
        self.assertIn("response.setResponseCode(", source)
        self.assertIn("response.setResponseMessage(", source)
        self.assertIn("ErrorCode.SYSTEM_ERROR.getCode()", source)
        self.assertIn("ErrorCode.SYSTEM_ERROR.getMessage()", source)

    def test_manager_remains_business_only(self) -> None:
        project = self.generate()
        manager = next(project.rglob("ExampleQueryManager.java"))
        source = manager.read_text(encoding="utf-8")
        self.assertNotIn("SensitiveLog", source)
        self.assertNotIn("LOGGER", source)
        self.assertIn("// ir-engine:managed:start business-stub", source)

    def test_sensitive_log_redacts_and_truncates(self) -> None:
        project = self.generate()
        helper = next(project.rglob("utils/SensitiveLog.java"))
        source = helper.read_text(encoding="utf-8")

        self.assertIn("MAX_CHARS = 4096", source)
        self.assertIn("replaceAll(\"\\\"$1\\\":\\\"***\\\"\")", source)
        self.assertIn("Pattern.CASE_INSENSITIVE", source)
        self.assertNotIn("$$1", source)

    def test_log4j2_configuration_and_dependency_are_generated(self) -> None:
        project = self.generate()
        scaffold = json.loads(
            (project / "scaffold-manifest.json").read_text(encoding="utf-8")
        )
        impl_module = scaffold["modules"]["impl"]

        pom = (project / impl_module / "pom.xml").read_text(encoding="utf-8")
        self.assertIn("spring-boot-starter-log4j2", pom)
        self.assertIn("spring-boot-starter-logging", pom)
        self.assertIn("spring-boot-starter-web", pom)

        log4j2 = (
            project / impl_module / "src/main/resources/log4j2.xml"
        ).read_text(encoding="utf-8")
        self.assertIn("<RollingFile", log4j2)
        self.assertIn("<Console", log4j2)
        self.assertIn('<Root level="INFO">', log4j2)
        self.assertIn("adapter.log", log4j2)

    def test_plain_profile_does_not_emit_log4j2_service_imports(self) -> None:
        project = self.root / "plain"
        generate_project(EXAMPLE_IR, project)
        manager = next(project.rglob("ExampleQueryManager.java"))
        source = manager.read_text(encoding="utf-8")
        self.assertNotIn("SensitiveLog", source)
        for pom in project.rglob("pom.xml"):
            self.assertNotIn(
                "spring-boot-starter-log4j2",
                pom.read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()