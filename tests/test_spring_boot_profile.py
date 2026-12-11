from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ir_engine.generator import emit_project, generate_project, scaffold_project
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
            self.assertNotIn("@Value", application_construct)

            apollo_config = (java_root / "config/ApolloConfig.java").read_text(
                encoding="utf-8"
            )
            self.assertIn("@Configuration", apollo_config)
            self.assertIn('@Value("${adapter.charset:UTF-8}")', apollo_config)
            self.assertIn("public String getCharset()", apollo_config)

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

    def test_none_crypto_disables_encryption_switch(self) -> None:
        from ir_engine.emitters.spring_boot import _application_yaml

        none_ir = {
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
                        "transactionCode": "query",
                        "schemeId": "NONE",
                        "algorithms": {
                            "keyTransport": "NONE",
                            "payloadCipher": "NONE",
                            "mode": "NONE",
                            "signature": "NONE",
                        },
                        "ciphertextEncoding": "NONE",
                        "keyReferences": [],
                    }
                ]
            },
            "fieldTables": [],
        }
        rendered = _application_yaml(none_ir)
        self.assertNotIn("encryption-enabled", rendered)
        self.assertNotIn("crypto:", rendered)

        envelope_ir = {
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
                        "transactionCode": "query",
                        "schemeId": "ENVELOPE_SM2_SM4",
                        "ciphertextEncoding": "HEX",
                    }
                ]
            },
            "fieldTables": [],
        }
        self.assertIn(
            "encryption-enabled: ${ADAPTER_CRYPTO_ENABLED:true}",
            _application_yaml(envelope_ir),
        )

    def test_none_crypto_emits_no_crypto_content(self) -> None:
        from ir_engine.validator import validate_project
        from ir_pipeline.decision import decide_complete_ir

        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        ir.pop("generationDecisions", None)
        policy = ir["cryptography"]["policies"][0]
        policy["schemeId"] = "NONE"
        policy["algorithms"] = {
            "keyTransport": "NONE",
            "payloadCipher": "NONE",
            "mode": "NONE",
            "signature": "NONE",
        }
        policy["ciphertextEncoding"] = "NONE"
        policy["keyReferences"] = []
        policy.pop("sessionKey", None)
        ir["cryptography"]["policies"] = [policy]
        decided = decide_complete_ir({"partialIr": ir, "complete": True}).ir

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            ir_path = base / "none-ir.json"
            ir_path.write_text(
                json.dumps(decided, ensure_ascii=False), encoding="utf-8"
            )
            project = base / "project"
            generate_project(ir_path, project, profile="spring-boot")

            crypto_paths = [
                path
                for path in project.rglob("*")
                if "crypto" in str(path.relative_to(project)).lower()
            ]
            self.assertEqual([], crypto_paths)
            for path in project.rglob("*"):
                if path.is_file() and path.suffix in {
                    ".java",
                    ".yml",
                    ".properties",
                    ".xml",
                }:
                    text = path.read_text(encoding="utf-8", errors="ignore").lower()
                    self.assertNotIn("crypto", text, str(path))
                    self.assertNotIn("encryption", text, str(path))

            report = validate_project(ir_path, project)
            self.assertTrue(
                report["passed"], json.dumps(report, ensure_ascii=False, indent=2)
            )

    def test_crypto_block_matches_region_profile_value_keys(self) -> None:
        from ir_engine.emitters.spring_boot import _application_yaml

        symmetric_ir = {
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
                        "transactionCode": "query",
                        "schemeId": "SYMMETRIC",
                        "algorithms": {
                            "keyTransport": "NONE",
                            "payloadCipher": "AES",
                            "mode": "CBC",
                            "signature": "NONE",
                        },
                        "ciphertextEncoding": "BASE64",
                    }
                ]
            },
            "fieldTables": [],
        }
        rendered = _application_yaml(symmetric_ir)
        self.assertIn("  crypto:", rendered)
        self.assertIn("    scheme: SYMMETRIC", rendered)
        self.assertIn("    aes-key: ${ADAPTER_AES_KEY:}", rendered)
        self.assertIn("    iv: ${ADAPTER_CRYPTO_IV:}", rendered)
        self.assertNotIn("static-sm4-key", rendered)
        self.assertNotIn("peer-public-key", rendered)
        self.assertIn(
            'ciphertext-encoding: "${ADAPTER_CIPHERTEXT_ENCODING:BASE64}"', rendered
        )

        triple_des_ecb_ir = {
            "communications": symmetric_ir["communications"],
            "cryptography": {
                "policies": [
                    {
                        "transactionCode": "query",
                        "schemeId": "SYMMETRIC",
                        "algorithms": {
                            "keyTransport": "NONE",
                            "payloadCipher": "TRIPLE_DES",
                            "mode": "ECB",
                            "signature": "NONE",
                        },
                        "ciphertextEncoding": "HEX",
                    }
                ]
            },
            "fieldTables": [],
        }
        ecb_rendered = _application_yaml(triple_des_ecb_ir)
        self.assertIn("    des-ede-key: ${ADAPTER_DES_EDE_KEY:}", ecb_rendered)
        self.assertNotIn("    iv:", ecb_rendered)

    def test_crypto_config_none_branch_uses_noop_provider(self) -> None:
        from ir_engine import skeleton

        none_ir = {
            "cryptography": {"policies": [{"transactionCode": "query", "schemeId": "NONE"}]}
        }
        envelope_ir = {
            "cryptography": {
                "policies": [
                    {"transactionCode": "query", "schemeId": "ENVELOPE_SM2_SM4"}
                ]
            }
        }
        self.assertFalse(
            skeleton.impl_java_file_enabled(
                "utils/crypto/NoopCryptoProvider.java", none_ir
            )
        )
        self.assertTrue(
            skeleton.impl_java_file_enabled(
                "utils/crypto/NoopCryptoProvider.java", envelope_ir
            )
        )

        engine = TemplateEngine(profile_subdir="spring-boot")
        rendered = engine.render(
            "skeleton/utils_crypto_CryptoConfig.java.tpl",
            {
                "package": "com.example.gjjadapter.utils.crypto",
                "base_package": "com.example.gjjadapter",
            },
        )
        self.assertIn("NoopCryptoProvider.INSTANCE", rendered)
        self.assertIn("familyOf", rendered)

    def test_socket_construct_template_uses_spring_beans(self) -> None:
        engine = TemplateEngine(profile_subdir="spring-boot")
        rendered = engine.render(
            "skeleton/config_SocketConstruct.java.tpl",
            {
                "package": "com.example.gjjadapter.config",
                "base_package": "com.example.gjjadapter",
                "frame_codec_class": "SocketFrameCodec",
                "socket_imports": "",
                "socket_registrations_spring": (
                    "        final Bdc001SocketHandler handler = new Bdc001SocketHandler(\n"
                    "                applicationContext.getBean(Bdc001InteractImpl.class));"
                ),
                "crypto_transport_imports": "",
                "crypto_transport_param": "",
                "crypto_transport_arg": "",
            },
        )

        self.assertIn("applicationContext.getBean", rendered)
        self.assertIn("ApplicationContext applicationContext", rendered)


class ProfileResolutionTests(unittest.TestCase):
    """画像优先级：CLI > 环境变量 > IR 决策 > 默认 plain-java。"""

    def test_environment_variable_selects_profile(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            os.environ, {"ADAPTER_EMITTER_PROFILE": "spring-boot"}
        ):
            project = Path(directory) / "env-project"
            manifest = generate_project(IR_PATH, project)

            self.assertEqual("spring-boot", manifest["emitterProfile"])
            self.assertEqual("environment", manifest["profileSource"])
            scaffold = json.loads(
                (project / "scaffold-manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual("spring-boot", scaffold["emitterProfile"])
            self.assertEqual("environment", scaffold["profileSource"])

    def test_cli_profile_overrides_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            os.environ, {"ADAPTER_EMITTER_PROFILE": "hades"}
        ):
            project = Path(directory) / "cli-project"
            manifest = generate_project(IR_PATH, project, profile="spring-boot")

            self.assertEqual("spring-boot", manifest["emitterProfile"])
            self.assertEqual("cli", manifest["profileSource"])

    def test_ir_profile_used_without_cli_or_environment(self) -> None:
        ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
        ir["generationDecisions"]["emitterProfile"] = "spring-boot"
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            os.environ, {}, clear=False
        ):
            os.environ.pop("ADAPTER_EMITTER_PROFILE", None)
            ir_path = Path(directory) / "ir.json"
            ir_path.write_text(
                json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            manifest = generate_project(ir_path, Path(directory) / "ir-project")

            self.assertEqual("spring-boot", manifest["emitterProfile"])
            self.assertEqual("ir", manifest["profileSource"])

    def test_invalid_environment_profile_raises(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            os.environ, {"ADAPTER_EMITTER_PROFILE": "nope"}
        ):
            with self.assertRaises(ValueError) as context:
                generate_project(IR_PATH, Path(directory) / "bad-project")
            self.assertIn("ADAPTER_EMITTER_PROFILE", str(context.exception))

    def test_existing_scaffold_cannot_switch_profile(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "fixed-project"
            scaffold_project(IR_PATH, project)
            with mock.patch.dict(
                os.environ, {"ADAPTER_EMITTER_PROFILE": "spring-boot"}
            ):
                with self.assertRaises(ValueError) as context:
                    emit_project(IR_PATH, project)
            self.assertIn("不能切换", str(context.exception))


if __name__ == "__main__":
    unittest.main()