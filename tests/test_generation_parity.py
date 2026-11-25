from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_engine.artifact_contract import (  # noqa: E402
    ARTIFACT_ROLE_LAYERS,
    LAYER_CHECK_ROLES,
)
from ir_engine.blueprint_extension import (  # noqa: E402
    ROLE_LAYERS as EXTENSION_ROLE_LAYERS,
    ROLE_NAME_FIELDS,
    extend_project_copy,
)
from ir_engine.managed import end_marker, start_marker  # noqa: E402
from project_distiller.generation_blueprint import ARTIFACT_SPECS  # noqa: E402
from tests.test_blueprint_extension import _fixture, _load_json  # noqa: E402
from webapp.integration_mode import (  # noqa: E402
    GENERATION_ROLE_LAYERS,
    LAYER_CHECK_ROLE_LAYERS,
)


class GenerationParityTests(unittest.TestCase):
    """Guard the semantics the new-project and extension paths must share."""

    def test_role_layers_and_naming_fields_share_one_definition(self):
        self.assertIs(EXTENSION_ROLE_LAYERS, ARTIFACT_ROLE_LAYERS)
        self.assertIs(GENERATION_ROLE_LAYERS, ARTIFACT_ROLE_LAYERS)
        self.assertIs(LAYER_CHECK_ROLE_LAYERS, LAYER_CHECK_ROLES)
        self.assertFalse(set(LAYER_CHECK_ROLE_LAYERS) & set(EXTENSION_ROLE_LAYERS))
        self.assertEqual(
            {(role, layer) for role, layer, _name in ARTIFACT_SPECS},
            set(EXTENSION_ROLE_LAYERS.items()),
        )
        self.assertEqual(
            {role for role, _layer, _name in ARTIFACT_SPECS},
            set(ROLE_NAME_FIELDS),
        )

    def test_blueprint_classes_follow_ir_artifact_decisions(self):
        with tempfile.TemporaryDirectory(prefix="parity-naming-") as temporary:
            fixture = _fixture(Path(temporary))
            ir = _load_json(fixture["ir"])
            blueprint = _load_json(fixture["blueprint"])
            names = {
                item["transactionCode"]: item
                for item in ir["generationDecisions"]["artifactNames"]
            }
            artifacts = {
                (item["transactionCode"], item["artifactRole"]): item
                for item in blueprint["artifacts"]
            }
            for transaction_code, decision in names.items():
                expected = {
                    "API_CONTRACT": decision["classBaseName"] + "Api",
                    "REQUEST_DTO": decision["requestClassName"],
                    "RESPONSE_DTO": decision["responseClassName"],
                    "ENTRY_CONTROLLER": decision["classBaseName"] + "Controller",
                    "ORCHESTRATION": decision["interactClassName"],
                    "BUSINESS_MANAGER": decision["managerClassName"],
                    "BUSINESS_CONTEXT": decision["contextClassName"],
                }
                for role, class_name in expected.items():
                    self.assertEqual(
                        class_name, artifacts[(transaction_code, role)]["class"]
                    )

    def test_extension_only_adds_the_documented_artifact_family(self):
        with tempfile.TemporaryDirectory(prefix="parity-family-") as temporary:
            fixture = _fixture(Path(temporary))
            manifest = extend_project_copy(
                fixture["project"], fixture["ir"], fixture["blueprint"]
            )
            paths = [item["path"] for item in manifest["changes"]]
            for forbidden in (
                "/repository/",
                "/web/",
                "/security/",
                "/src/test/",
                "GlobalExceptionHandler",
                "TokenService",
                "pom.xml",
            ):
                self.assertFalse(
                    any(forbidden in path for path in paths),
                    f"{forbidden} 不应出现在扩展新增文件族中: {paths}",
                )
            roles = {
                item["artifactRole"]
                for item in _load_json(fixture["blueprint"])["artifacts"]
            }
            self.assertEqual(7, len(roles))

            blueprint = _load_json(fixture["blueprint"])
            manager = next(
                item
                for item in blueprint["artifacts"]
                if item["artifactRole"] == "BUSINESS_MANAGER"
            )
            manager_source = (fixture["project"] / manager["outputPath"]).read_text(
                encoding="utf-8"
            )
            self.assertIn(start_marker("business-stub"), manager_source)
            self.assertIn(end_marker(), manager_source)


if __name__ == "__main__":
    unittest.main()