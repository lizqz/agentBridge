from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import generate_project
from ir_engine.templating import TemplateEngine

ROOT = Path(__file__).resolve().parents[1]
IR_PATH = ROOT / "ir" / "example-ir.json"


class SpringBootProfileScaffoldTests(unittest.TestCase):
    def test_scaffold_uses_spring_boot_conventions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "project"
            manifest = generate_project(IR_PATH, project, profile="spring-boot")

            self.assertEqual("spring-boot", manifest["emitterProfile"])
            scaffold = json.loads(
                (project / "scaffold-manifest.json").read_text(encoding="utf-8")
            )
            impl_module = scaffold["modules"]["impl"]
            java_root = (
                project
                / impl_module
                / "src/main/java"
                / Path(*scaffold["basePackage"].split("."))
            )
            resources = project / impl_module / "src/main/resources"

            application = (java_root / "boot/Application.java").read_text(
                encoding="utf-8"
            )
            self.assertIn("@SpringBootApplication", application)
            self.assertIn("SpringApplication.run", application)

            application_construct = (
                java_root / "config/ApplicationConstruct.java"
            ).read_text(encoding="utf-8")
            self.assertIn("@Configuration", application_construct)
            self.assertIn("@Bean", application_construct)
            self.assertIn("adapter.charset", application_construct)

            self.assertFalse((java_root / "config/SocketConstruct.java").exists())
            self.assertFalse((java_root / "socket").exists())

            manager_files = sorted(
                path
                for path in (java_root / "manager").glob("*Manager.java")
                if not path.name.startswith("Abstract")
            )
            self.assertTrue(manager_files)
            self.assertIn("@Service", manager_files[0].read_text(encoding="utf-8"))

            interact_files = sorted(
                path
                for path in (java_root / "impl").glob("*InteractImpl.java")
                if not path.name.startswith("Abstract")
            )
            self.assertTrue(interact_files)
            self.assertIn("@Service", interact_files[0].read_text(encoding="utf-8"))

            self.assertTrue((resources / "application.yml").is_file())
            self.assertFalse((resources / "application.properties").exists())
            application_yaml = (resources / "application.yml").read_text(
                encoding="utf-8"
            )
            self.assertIn("message-format: JSON", application_yaml)
            self.assertIn("charset: ${ADAPTER_CHARSET:UTF-8}", application_yaml)
            self.assertNotIn("socket:", application_yaml)

            module_pom = (project / impl_module / "pom.xml").read_text(encoding="utf-8")
            self.assertIn("spring-boot-maven-plugin", module_pom)
            self.assertIn("spring-boot-starter-web", module_pom)
            self.assertIn("spring-boot-starter-test", module_pom)

            readme = (project / "README.md").read_text(encoding="utf-8")
            self.assertIn("Spring Boot", readme)
            self.assertIn("java -jar", readme)

    def test_ciphertext_encoding_default_is_yaml_safe(self) -> None:
        from ir_engine.emitters.spring_boot import (
            _application_yaml,
            _ciphertext_encoding_default,
        )

        self.assertEqual(
            "TBD_GETTOKEN_CIPHERTEXT_ENCODING",
            _ciphertext_encoding_default(
                {
                    "referenceName": "TBD_GETTOKEN_CIPHERTEXT_ENCODING",
                    "referenceType": "DEPLOYMENT_PLACEHOLDER",
                }
            ),
        )
        self.assertEqual("HEX", _ciphertext_encoding_default({"bad": "x"}))
        self.assertEqual("HEX", _ciphertext_encoding_default({"referenceName": "a b"}))
        self.assertEqual("BASE64", _ciphertext_encoding_default("base64"))
        self.assertEqual("HEX", _ciphertext_encoding_default("OTHER"))

        rendered = _application_yaml(
            {
                "communications": [
                    {
                        "entryType": "HTTP",
                        "messageFormat": "JSON",
                        "characterEncoding": "UTF-8",
                    }
                ],
                "cryptography": {
                    "policies": [
                        {
                            "schemeId": "STATIC_SM4_ECB",
                            "ciphertextEncoding": {
                                "referenceName": "TBD_GETTOKEN_CIPHERTEXT_ENCODING",
                                "referenceType": "DEPLOYMENT_PLACEHOLDER",
                            },
                        }
                    ]
                },
                "fieldTables": [],
            }
        )
        self.assertIn(
            'ciphertext-encoding: "${ADAPTER_CIPHERTEXT_ENCODING:'
            'TBD_GETTOKEN_CIPHERTEXT_ENCODING}"',
            rendered,
        )
        self.assertNotIn("'referenceName'", rendered)
        encoding_line = next(
            line for line in rendered.splitlines() if "ciphertext-encoding" in line
        )
        self.assertRegex(
            encoding_line,
            r'^    ciphertext-encoding: "\$\{ADAPTER_CIPHERTEXT_ENCODING:'
            r'[A-Za-z0-9_.\-/]+\}"$',
        )

    def test_socket_construct_template_uses_spring_beans(self) -> None:
        engine = TemplateEngine(profile_subdir="spring-boot")
        rendered = engine.render(
            "skeleton/config_SocketConstruct.java.tpl",
            {
                "package": "com.example.gjjadapter.config",
                "base_package": "com.example.gjjadapter",
                "socket_imports": "",
                "socket_registrations_spring": (
                    "        final Bdc001SocketHandler handler = new Bdc001SocketHandler(\n"
                    "                applicationContext.getBean(Bdc001InteractImpl.class));"
                ),
            },
        )

        self.assertIn("applicationContext.getBean", rendered)
        self.assertIn("ApplicationContext applicationContext", rendered)


if __name__ == "__main__":
    unittest.main()