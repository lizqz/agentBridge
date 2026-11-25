from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_engine.blueprint_extension import (
    BlueprintExtensionError,
    extend_project_copy,
    validate_blueprint_extension,
)
from ir_engine.common import canonical_json, sha256_file
from project_distiller.contract_io import SKELETON_TEMPLATE_SCHEMA, write_contract
from project_distiller.generation_blueprint import (
    build_generation_blueprint,
    write_generation_blueprint,
)

GJJ_PROJECT = ROOT / "GjjAdapter/gjjadapter-three-module-skeleton"
STABLE_COMPLETE_IR = ROOT / "ir/example-ir.json"


class BlueprintExtensionTests(unittest.TestCase):
    def test_stable_ir_extends_real_gjj_copy_and_compiles(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-extension-") as temporary:
            fixture = _fixture(Path(temporary))
            original_hashes = _file_hashes(GJJ_PROJECT)

            manifest = extend_project_copy(
                fixture["project"], fixture["ir"], fixture["blueprint"]
            )
            report = validate_blueprint_extension(
                fixture["project"], fixture["ir"], fixture["blueprint"]
            )

            self.assertEqual(8, len(manifest["changes"]))
            self.assertTrue(
                all(item["operation"] == "ADD" for item in manifest["changes"])
            )
            self.assertTrue(report["passed"], report)
            self.assertEqual(5, report["summary"]["passed"])
            self.assertEqual("javac", report["checks"][-1]["details"]["tool"])
            self.assertEqual(original_hashes, _file_hashes(GJJ_PROJECT))

            code_enum = (
                fixture["project"]
                / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
                / "constant/GeneratedCodeEnum.java"
            )
            self.assertTrue(code_enum.is_file())
            code_enum_source = code_enum.read_text(encoding="utf-8")
            self.assertIn("public final class GeneratedCodeEnum {", code_enum_source)
            self.assertIn("public enum CategoryTypeSource {", code_enum_source)
            self.assertIn('CODE_A("A"', code_enum_source)
            self.assertFalse(manifest["skippedArtifacts"])

            request = (
                fixture["project"]
                / "gjjadapter-service-api/src/main/java/com/example/gjjadapter/in"
                / "LoanRepaymentRequest.java"
            )
            manager = (
                fixture["project"]
                / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter/manager"
                / "LoanRepaymentManager.java"
            )
            transaction_api = (
                fixture["project"]
                / "gjjadapter-service-api/src/main/java/com/example/gjjadapter/api"
                / "LoanRepaymentApi.java"
            )
            self.assertIn("private String referenceNo;", request.read_text(encoding="utf-8"))
            self.assertIn(
                "extends com.example.gjjadapter.manager.AbstractBizManager",
                manager.read_text(encoding="utf-8"),
            )
            self.assertIn(
                "loanRepayment(", transaction_api.read_text(encoding="utf-8")
            )

    def test_existing_code_enum_is_left_untouched(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-enum-skip-") as temporary:
            fixture = _fixture(Path(temporary))
            code_enum = (
                fixture["project"]
                / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
                / "constant/GeneratedCodeEnum.java"
            )
            code_enum.parent.mkdir(parents=True, exist_ok=True)
            code_enum.write_text("// legacy enum\n", encoding="utf-8")
            before = code_enum.read_bytes()

            manifest = extend_project_copy(
                fixture["project"], fixture["ir"], fixture["blueprint"]
            )
            report = validate_blueprint_extension(
                fixture["project"],
                fixture["ir"],
                fixture["blueprint"],
                compile_project=False,
            )

            self.assertEqual(7, len(manifest["changes"]))
            self.assertEqual(1, len(manifest["skippedArtifacts"]))
            self.assertEqual(before, code_enum.read_bytes())
            warnings = [
                item["id"]
                for item in report["checks"]
                if item.get("status") == "warning"
            ]
            self.assertIn("existing_code_enum_untouched", warnings)

    def test_role_level_annotations_reach_blueprint_and_sources(self):
        annotation = "org.springframework.web.bind.annotation.RestController"
        shared = "org.springframework.boot.autoconfigure.SpringBootApplication"
        with tempfile.TemporaryDirectory(prefix="blueprint-annotations-") as temporary:
            fixture = _fixture(
                Path(temporary),
                common_annotations=[
                    {
                        "artifactRole": "ENTRY_CONTROLLER",
                        "annotations": [annotation],
                        **_metadata(),
                    },
                    {
                        "artifactRole": "ENTRY_CONTROLLER",
                        "annotations": [
                            "org.springframework.web.bind.annotation.RequestMapping"
                        ],
                        **_metadata(),
                    },
                    {
                        "artifactRole": "SHARED_COMPONENT",
                        "annotations": [shared],
                        **_metadata(),
                    },
                ],
            )
            blueprint = _load_json(fixture["blueprint"])
            by_role = {item["artifactRole"]: item for item in blueprint["artifacts"]}
            self.assertEqual([annotation], by_role["ENTRY_CONTROLLER"]["annotations"])
            self.assertEqual([], by_role["REQUEST_DTO"]["annotations"])

            extend_project_copy(fixture["project"], fixture["ir"], fixture["blueprint"])
            controller = (
                fixture["project"]
                / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter/controller"
                / "LoanRepaymentController.java"
            ).read_text(encoding="utf-8")
            request = (
                fixture["project"]
                / "gjjadapter-service-api/src/main/java/com/example/gjjadapter/in"
                / "LoanRepaymentRequest.java"
            ).read_text(encoding="utf-8")
            self.assertIn(f"@{annotation}", controller)
            self.assertNotIn(shared, request)

            report = validate_blueprint_extension(
                fixture["project"],
                fixture["ir"],
                fixture["blueprint"],
                compile_project=False,
            )
            self.assertTrue(report["passed"], report)
            self.assertEqual(0, report["summary"]["warnings"])

    def test_runtime_wiring_gap_is_reported_as_warning(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-wiring-") as temporary:
            fixture = _fixture(Path(temporary))
            extend_project_copy(fixture["project"], fixture["ir"], fixture["blueprint"])
            report = validate_blueprint_extension(
                fixture["project"],
                fixture["ir"],
                fixture["blueprint"],
                compile_project=False,
            )

            self.assertTrue(report["passed"], report)
            self.assertEqual(5, report["summary"]["passed"])
            self.assertEqual(1, report["summary"]["warnings"])
            wiring = next(
                item for item in report["checks"] if item["id"] == "runtime_wiring"
            )
            self.assertEqual("warning", wiring["status"])
            self.assertFalse(wiring["passed"])
            self.assertTrue(
                any(
                    "未声明 HTTP 路由注解" in item["message"]
                    for item in wiring["issues"]
                ),
                wiring,
            )

    def test_existing_artifact_rejects_before_any_write(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-conflict-") as temporary:
            fixture = _fixture(Path(temporary))
            conflict = (
                fixture["project"]
                / "gjjadapter-service-api/src/main/java/com/example/gjjadapter/in"
                / "LoanRepaymentRequest.java"
            )
            conflict.parent.mkdir(parents=True, exist_ok=True)
            conflict.write_text("package collision;\n", encoding="utf-8")
            before = _file_hashes(fixture["project"])

            with self.assertRaisesRegex(BlueprintExtensionError, "新增产物路径已存在"):
                extend_project_copy(
                    fixture["project"], fixture["ir"], fixture["blueprint"]
                )

            self.assertEqual(before, _file_hashes(fixture["project"]))
            self.assertFalse((fixture["project"] / "change-manifest.json").exists())

    def test_nonexistent_ir_reference_cannot_be_bypassed_by_argument(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-ir-reference-") as temporary:
            fixture = _fixture(Path(temporary))
            blueprint = _load_json(fixture["blueprint"])
            blueprint["confirmedIrRef"]["path"] = "does/not/exist/complete-ir.json"
            _write_json(fixture["blueprint"], blueprint)
            before = _file_hashes(fixture["project"])

            with self.assertRaisesRegex(BlueprintExtensionError, "蓝图引用文件不存在"):
                extend_project_copy(
                    fixture["project"], fixture["ir"], fixture["blueprint"]
                )

            self.assertEqual(before, _file_hashes(fixture["project"]))
            self.assertFalse((fixture["project"] / "change-manifest.json").exists())

    def test_manifest_cannot_authorize_baseline_modification(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-manifest-") as temporary:
            fixture = _fixture(Path(temporary))
            extend_project_copy(
                fixture["project"], fixture["ir"], fixture["blueprint"]
            )
            readme = fixture["project"] / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8") + "\nUNAUTHORIZED\n",
                encoding="utf-8",
            )
            manifest_path = fixture["project"] / "change-manifest.json"
            manifest = _load_json(manifest_path)
            result_hash = sha256_file(readme)
            manifest["resultFiles"]["README.md"] = result_hash
            manifest["resultProjectSha256"] = hashlib.sha256(
                canonical_json(manifest["resultFiles"]).encode("utf-8")
            ).hexdigest()
            manifest["changes"].append(
                {
                    "path": "README.md",
                    "operation": "MODIFY",
                    "artifactIds": [],
                    "baselineSha256": manifest["baselineFiles"]["README.md"],
                    "resultSha256": result_hash,
                }
            )
            _write_json(manifest_path, manifest)

            report = validate_blueprint_extension(
                fixture["project"],
                fixture["ir"],
                fixture["blueprint"],
                compile_project=False,
            )

            self.assertFalse(report["passed"])
            issues = _issues(report)
            self.assertTrue(
                any("只允许新增蓝图产物" in item for item in issues), issues
            )
            self.assertTrue(
                any("未授权的基线文件变更" in item for item in issues), issues
            )

    def test_unready_template_cannot_produce_ready_blueprint(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-readiness-") as temporary:
            root = Path(temporary)
            ir_path = _write_stable_ir(root / "complete-ir.json")
            template = _ready_template()
            template["readiness"] = {
                "status": "NEEDS_CONFIRMATION",
                "reasons": ["测试模板仍有未解决决策。"],
                "requiredConfirmations": ["$.layers"],
            }
            template["unresolved"] = [_unresolved_decision()]
            template_path = write_contract(
                template,
                schema_path=SKELETON_TEMPLATE_SCHEMA,
                output_path=root / "skeleton-template.v1.json",
            )

            blueprint = build_generation_blueprint(
                confirmed_ir_path=ir_path,
                skeleton_template_path=template_path,
                placement_selections=_placements(),
                template_confirmation_status="CONFIRMED",
            )

            self.assertEqual("NEEDS_CONFIRMATION", blueprint["readiness"]["status"])
            self.assertEqual(2, blueprint["readiness"]["unresolvedCount"])
            self.assertTrue(
                any("骨架模板尚未就绪" in item for item in blueprint["readiness"]["reasons"])
            )

    def test_tampered_generated_source_is_reported(self):
        with tempfile.TemporaryDirectory(prefix="blueprint-tamper-") as temporary:
            fixture = _fixture(Path(temporary))
            extend_project_copy(
                fixture["project"], fixture["ir"], fixture["blueprint"]
            )
            target = (
                fixture["project"]
                / "gjjadapter-service-api/src/main/java/com/example/gjjadapter/in"
                / "LoanRepaymentRequest.java"
            )
            target.write_text(
                target.read_text(encoding="utf-8").replace(
                    "private String referenceNo;", "private String tampered;"
                ),
                encoding="utf-8",
            )

            report = validate_blueprint_extension(
                fixture["project"],
                fixture["ir"],
                fixture["blueprint"],
                compile_project=False,
            )

            self.assertFalse(report["passed"])
            issues = _issues(report)
            self.assertTrue(any("结果快照不一致" in item for item in issues), issues)
            self.assertTrue(any("DTO 字段与 IR 不匹配" in item for item in issues), issues)


def _fixture(
    root: Path, *, common_annotations: list[dict[str, Any]] | None = None
) -> dict[str, Path]:
    project = root / "java-project"
    shutil.copytree(
        GJJ_PROJECT,
        project,
        ignore=shutil.ignore_patterns("target", ".DS_Store"),
    )
    ir_path = _write_stable_ir(root / "complete-ir.json")
    template_path = write_contract(
        _ready_template(common_annotations),
        schema_path=SKELETON_TEMPLATE_SCHEMA,
        output_path=root / "skeleton-template.v1.json",
    )
    blueprint_path = write_generation_blueprint(
        confirmed_ir_path=ir_path,
        skeleton_template_path=template_path,
        placement_selections=_placements(),
        output_path=root / "generation-blueprint.v1.json",
        template_confirmation_status="CONFIRMED",
    )
    blueprint = _load_json(blueprint_path)
    if blueprint["readiness"]["status"] != "READY":
        raise AssertionError(blueprint["readiness"])
    return {
        "project": project,
        "ir": ir_path,
        "template": template_path,
        "blueprint": blueprint_path,
    }


def _write_stable_ir(path: Path) -> Path:
    source = _load_json(STABLE_COMPLETE_IR)
    replacements = {
        "TX_A": "TX_NEW",
        "ExampleQuery": "LoanRepayment",
        "exampleQuery": "loanRepayment",
    }
    _write_json(path, _replace_strings(source, replacements))
    return path


def _replace_strings(value: Any, replacements: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _replace_strings(item, replacements) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_strings(item, replacements) for item in value]
    if isinstance(value, str):
        for old, new in replacements.items():
            value = value.replace(old, new)
    return value


def _ready_template(common_annotations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    modules = [
        _module("api", "gjjadapter-service-api", "api"),
        _module("db", "gjjadapter-db", "db"),
        _module("impl", "gjjadapter-service-impl", "impl"),
    ]
    layer_packages = {
        "entry": ("impl", "com.example.gjjadapter.controller"),
        "orchestration": ("impl", "com.example.gjjadapter.impl"),
        "business": ("impl", "com.example.gjjadapter.manager"),
        "adaptation": ("impl", "com.example.gjjadapter.utils"),
        "downstream": ("impl", "com.example.gjjadapter.esb"),
        "config": ("impl", "com.example.gjjadapter.config"),
        "db": ("db", "com.example.gjjadapter.db2.mapper"),
    }
    layers = [
        _layer(layer, module_key, package_name)
        for layer, (module_key, package_name) in layer_packages.items()
    ]
    return {
        "templateVersion": "1.0",
        "templateId": "skeleton-stable-gjj-test",
        "templateName": "gjjadapter-three-module-skeleton",
        "generatedAt": "2026-01-01T00:00:00+08:00",
        "source": {
            "projectName": "gjjadapter-three-module-skeleton",
            "archiveName": "gjjadapter-three-module-skeleton.zip",
            "archiveSha256": "1" * 64,
            "distillationReportSha256": "2" * 64,
            "productionJavaSourceFiles": 71,
            "depends": {
                "engine": "Depends CLI test fixture",
                "sourceCoverage": 1.0,
                "productionTypeCoverage": 1.0,
            },
        },
        "build": _decision(
            system="MAVEN",
            rootDescriptor="pom.xml",
            packaging="pom",
            groupId="com.example",
            artifactId="gjjadapter-parent",
            version="1.0.0",
            javaVersion="1.8",
            sourceEncoding="UTF-8",
        ),
        "basePackage": _decision(value="com.example.gjjadapter"),
        "modulePrefix": _decision(value="gjjadapter"),
        "modules": modules,
        "layers": layers,
        "namingConventions": [],
        "typeContracts": [
            _type_contract(
                "REQUEST_DTO", "com.example.gjjadapter.in.base.BaseRequest", "api"
            ),
            _type_contract(
                "RESPONSE_DTO", "com.example.gjjadapter.out.base.BaseResponse", "api"
            ),
            _type_contract(
                "ORCHESTRATION",
                "com.example.gjjadapter.impl.AbstractInteractTemplate",
                "impl",
            ),
            _type_contract(
                "BUSINESS_MANAGER",
                "com.example.gjjadapter.manager.AbstractBizManager",
                "impl",
            ),
        ],
        "commonAnnotations": list(common_annotations or []),
        "resourcePlacements": [],
        "extensionPoints": [],
        "reusableComponents": [],
        "protectedPaths": [
            _protected("**/target/**", "IGNORE"),
            _protected("**/src/main/resources/**", "MERGE_ONLY"),
            _protected("gjjadapter-db/**", "NO_OVERWRITE"),
            _protected(
                "**/src/main/java/**/*Manager.java", "AST_MERGE_REQUIRED"
            ),
        ],
        "readiness": {
            "status": "READY",
            "reasons": ["稳定测试夹具已确认。"],
            "requiredConfirmations": [],
        },
        "unresolved": [],
    }


def _decision(**values: Any) -> dict[str, Any]:
    return {**values, **_metadata()}


def _metadata(*, confirmed: bool = True) -> dict[str, Any]:
    return {
        "evidence": [{"kind": "HUMAN", "description": "稳定测试夹具。"}],
        "confidenceStatus": "HUMAN_CONFIRMED" if confirmed else "NEEDS_CONFIRMATION",
        "humanConfirmation": {
            "status": "CONFIRMED" if confirmed else "PENDING",
            "summary": "稳定测试夹具已确认。" if confirmed else "待测试确认。",
        },
    }


def _module(key: str, path: str, role: str) -> dict[str, Any]:
    return _decision(
        key=key,
        artifactId=path,
        path=path,
        role=role,
        packaging="jar",
        dependencies=[],
    )


def _layer(layer: str, module_key: str, package_name: str) -> dict[str, Any]:
    return _decision(
        layer=layer,
        moduleKeys=[module_key],
        packageRoots=[
            {
                "moduleKey": module_key,
                "package": package_name,
                "exemplars": [package_name + ".Fixture"],
            }
        ],
        preferredGenerationPackage=package_name,
    )


def _type_contract(role: str, source_type: str, module_key: str) -> dict[str, Any]:
    return _decision(
        artifactRole=role,
        sourceType=source_type,
        moduleKey=module_key,
        typeKind="CLASS",
        extends=[],
        implements=[],
    )


def _protected(path_pattern: str, policy: str) -> dict[str, Any]:
    return _decision(
        pathPattern=path_pattern,
        policy=policy,
        reason="稳定测试保护规则。",
    )


def _unresolved_decision() -> dict[str, Any]:
    return {
        "id": "pending-layer-test",
        "fieldPath": "$.layers",
        "description": "测试模板层级待确认。",
        "candidates": ["entry"],
        **_metadata(confirmed=False),
    }


def _placements() -> list[dict[str, str]]:
    return [
        _placement(
            "API_CONTRACT",
            "entry",
            "gjjadapter-service-api",
            "com.example.gjjadapter.api",
        ),
        _placement(
            "REQUEST_DTO",
            "entry",
            "gjjadapter-service-api",
            "com.example.gjjadapter.in",
        ),
        _placement(
            "RESPONSE_DTO",
            "entry",
            "gjjadapter-service-api",
            "com.example.gjjadapter.out",
        ),
        _placement(
            "ENTRY_CONTROLLER",
            "entry",
            "gjjadapter-service-impl",
            "com.example.gjjadapter.controller",
        ),
        _placement(
            "ORCHESTRATION",
            "orchestration",
            "gjjadapter-service-impl",
            "com.example.gjjadapter.impl",
        ),
        _placement(
            "BUSINESS_MANAGER",
            "business",
            "gjjadapter-service-impl",
            "com.example.gjjadapter.manager",
        ),
        _placement(
            "BUSINESS_CONTEXT",
            "business",
            "gjjadapter-service-impl",
            "com.example.gjjadapter.manager",
        ),
    ]


def _placement(role: str, layer: str, module: str, package: str) -> dict[str, str]:
    return {
        "artifactRole": role,
        "layer": layer,
        "module": module,
        "package": package,
        "confirmationStatus": "CONFIRMED",
        "confirmationSummary": "用户确认生成位置。",
    }


def _issues(report: dict[str, Any]) -> list[str]:
    return [
        issue.get("message", "")
        for check in report["checks"]
        for issue in check.get("issues", [])
    ]


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _file_hashes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and "target" not in path.relative_to(root).parts
    }


if __name__ == "__main__":
    unittest.main()
