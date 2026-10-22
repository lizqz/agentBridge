from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_agent.workflow import (
    WorkflowServices,
    start_agent_workflow_session,
    stream_agent_workflow_session,
    workflow_session_state,
)
from project_distiller.contract_io import load_json
from tests.project_distiller_fakes import DeterministicProjectDistillerLLM
from webapp.integration_mode import (
    PlacementValidationError,
    analyze_integration_archive,
    build_extension_workflow_services,
    confirm_integration_placements,
    get_integration_context,
)

GJJ_PROJECT = ROOT / "GjjAdapter/gjjadapter-three-module-skeleton"
CURRENT_COMPLETE_IR = (
    ROOT / "generated/web-runs/b4f96e3c407440c59be1e2418e3333bd/complete-ir.json"
)
CURRENT_CONFIRMED_IR = (
    ROOT / "generated/web-runs/b4f96e3c407440c59be1e2418e3333bd/confirmed-ir.json"
)
CURRENT_DOCUMENT = ROOT / "公积金冲还商业贷款接口文档(4).docx"


class IntegratedTaskModeTests(unittest.TestCase):
    def test_real_zip_distill_confirm_generate_retry_and_validate(self):
        with tempfile.TemporaryDirectory(prefix="integrated-mode-") as temporary:
            temp = Path(temporary)
            archive = temp / "gjjadapter.zip"
            _zip_project(archive)
            original_hash = _sha256(archive)
            progress_events: list[tuple[float, str]] = []

            context_id, status, interpretation, rows, candidate_path = (
                analyze_integration_archive(
                    archive,
                    output_root=temp / "distiller-runs",
                    llm_callable=DeterministicProjectDistillerLLM(),
                    progress_callback=lambda value, description: progress_events.append(
                        (value, description)
                    ),
                )
            )
            self.assertIn("骨架理解完成", status)
            self.assertTrue(interpretation)
            self.assertEqual(14, len(rows))
            self.assertEqual(
                {
                    "entry",
                    "orchestration",
                    "business",
                    "adaptation",
                    "downstream",
                    "config",
                    "db",
                },
                {row[1] for row in rows},
            )
            self.assertEqual(
                7,
                sum(str(row[0]).startswith("LAYER_ANCHOR_") for row in rows),
            )
            self.assertTrue(Path(candidate_path).is_file())
            self.assertEqual(
                sorted(value for value, _description in progress_events),
                [value for value, _description in progress_events],
            )
            progress_text = "\n".join(
                description for _value, description in progress_events
            )
            self.assertIn("文件级依赖图（1/2）", progress_text)
            self.assertIn("类和方法级依赖图（2/2）", progress_text)
            self.assertIn("AI 逐类分析（第 1 批/", progress_text)
            self.assertIn("正在生成专业骨架解读报告", progress_text)
            self.assertEqual(0.99, progress_events[-1][0])

            invalid_rows = [
                list(row)
                for row in rows
                if row[0] not in {"LAYER_ANCHOR_ADAPTATION", "LAYER_ANCHOR_DB"}
            ]
            invalid_rows[0][2] = "missing-module"
            with self.assertRaises(PlacementValidationError) as failure:
                confirm_integration_placements(context_id, invalid_rows)
            self.assertTrue(
                any("adaptation 层" in item for item in failure.exception.issues)
            )
            self.assertTrue(any("db 层" in item for item in failure.exception.issues))
            self.assertTrue(
                any("missing-module" in item for item in failure.exception.issues)
            )

            confirmation, confirmed_id = confirm_integration_placements(
                context_id, rows
            )
            self.assertIn("已确认", confirmation)
            self.assertEqual(context_id, confirmed_id)
            context = get_integration_context(context_id, require_confirmed=True)
            confirmed_template = load_json(context.confirmed_template_path)
            self.assertEqual("READY", confirmed_template["readiness"]["status"])
            self.assertEqual([], confirmed_template["unresolved"])

            services = build_extension_workflow_services(
                context_id, WorkflowServices(), staging_root=temp
            )
            run_dir = temp / "agent-run"
            project = run_dir / "java-project"
            manifest = services.generate(
                CURRENT_COMPLETE_IR,
                project,
                ROOT / "ir/interface-adapter-ir.schema.json",
                clean=False,
            )
            first_report = services.validate(
                CURRENT_COMPLETE_IR,
                project,
                ROOT / "ir/interface-adapter-ir.schema.json",
            )
            self.assertEqual(28, len(manifest["changes"]))
            self.assertTrue(first_report["passed"], first_report)
            self.assertTrue((run_dir / "generation-blueprint.v1.json").is_file())
            blueprint = load_json(run_dir / "generation-blueprint.v1.json")
            self.assertEqual(7, len(blueprint["layerPlacementChecks"]))
            self.assertEqual(
                {"CONFIRMED"},
                {
                    item["humanConfirmation"]["status"]
                    for item in blueprint["layerPlacementChecks"]
                },
            )
            self.assertTrue((project / "change-manifest.json").is_file())
            self.assertTrue((project / "工作完成情况说明.md").is_file())
            self.assertFalse((project / "宸ヤ綔瀹屾垚鎯呭喌璇存槑.md").exists())

            generated_request = (
                project
                / "gjjadapter-service-api/src/main/java/com/example/gjjadapter/in"
                / "Zjsz001Request.java"
            )
            generated_request.write_text("tampered", encoding="utf-8")
            services.generate(
                CURRENT_COMPLETE_IR,
                project,
                ROOT / "ir/interface-adapter-ir.schema.json",
                clean=True,
            )
            retry_report = services.validate(
                CURRENT_COMPLETE_IR,
                project,
                ROOT / "ir/interface-adapter-ir.schema.json",
            )
            self.assertTrue(retry_report["passed"], retry_report)
            self.assertIn(
                "public class Zjsz001Request",
                generated_request.read_text(encoding="utf-8"),
            )
            self.assertEqual(original_hash, _sha256(archive))

            confirmed_ir = load_json(CURRENT_CONFIRMED_IR)
            complete_ir = load_json(CURRENT_COMPLETE_IR)

            def fake_extract(*_args, **_kwargs):
                return {
                    "schemaVersion": "1.0",
                    "complete": True,
                    "partialIr": confirmed_ir,
                    "pendingConfirmations": [],
                }

            def fake_decide(*_args, **_kwargs):
                return SimpleNamespace(ir=complete_ir, report={"mode": "fixture"})

            workflow_services = build_extension_workflow_services(
                context_id,
                WorkflowServices(extract=fake_extract, decide=fake_decide),
                staging_root=temp,
            )
            session = start_agent_workflow_session(
                CURRENT_DOCUMENT,
                temp / "full-agent-run",
                services=workflow_services,
                max_generation_attempts=1,
            )
            list(stream_agent_workflow_session(session, confirmed_ir))
            final = workflow_session_state(session)
            self.assertEqual("completed", final["status"])
            self.assertTrue(final["validationPassed"], final["validationReport"])
            self.assertTrue(Path(final["generatedProjectPath"]).is_dir())
            self.assertTrue(
                Path(final["generationManifest"]["generationBlueprintPath"]).is_file()
            )
            self.assertTrue(
                Path(
                    final["generationManifest"]["confirmedSkeletonTemplatePath"]
                ).is_file()
            )
            self.assertEqual(original_hash, _sha256(archive))


def _zip_project(archive: Path) -> None:
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for source in sorted(GJJ_PROJECT.rglob("*")):
            relative = source.relative_to(GJJ_PROJECT)
            if (
                not source.is_file()
                or "target" in relative.parts
                or source.name == ".DS_Store"
            ):
                continue
            archive_relative = (
                Path("宸ヤ綔瀹屾垚鎯呭喌璇存槑.md")
                if relative == Path("工作完成情况说明.md")
                else relative
            )
            output.write(
                source,
                (Path(GJJ_PROJECT.name) / archive_relative).as_posix(),
            )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
