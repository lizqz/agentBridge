from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from project_distiller.errors import DependsEnvironmentError
from tests.project_distiller_fakes import DeterministicProjectDistillerLLM
from webapp.project_distiller_tab import RESULT_HEADERS, run_project_distillation

ROOT = Path(__file__).resolve().parents[1]


def ignore_progress(*_args, **_kwargs):
    return None


class ProjectDistillerWebTests(unittest.TestCase):
    def test_result_headers_present_ai_and_rule_as_independent_evidence(self):
        self.assertEqual(
            [
                "类名",
                "AI 初步判断（层级 + 具体理由）",
                "规则核验判断（层级 + 依据）",
                "交叉核验状态",
                "人工标注对照",
            ],
            RESULT_HEADERS,
        )

    def test_missing_upload_clears_table_and_disables_download(self):
        status, interpretation, rows, download = run_project_distillation(
            None,
            project_root=ROOT,
            progress=ignore_progress,
        )

        self.assertIn("请先上传", status)
        self.assertEqual("", interpretation)
        self.assertEqual([], rows)
        self.assertIsNone(download["value"])
        self.assertFalse(download["interactive"])

    def test_environment_failure_is_visible_and_clears_previous_results(self):
        with patch(
            "webapp.project_distiller_tab.analyze_project_archive",
            side_effect=DependsEnvironmentError("未找到 Depends CLI JAR"),
        ):
            status, interpretation, rows, download = run_project_distillation(
                "/tmp/example.zip",
                project_root=ROOT,
                progress=ignore_progress,
            )

        self.assertIn("未找到 Depends CLI JAR", status)
        self.assertEqual("", interpretation)
        self.assertEqual([], rows)
        self.assertIsNone(download["value"])
        self.assertFalse(download["interactive"])

    def test_real_skeleton_upload_returns_table_and_download(self):
        project = ROOT / "GjjAdapter" / "gjjadapter-three-module-skeleton"
        with tempfile.TemporaryDirectory(prefix="distiller-web-test-") as temporary:
            archive = Path(temporary) / "gjjadapter-three-module-skeleton.zip"
            with zipfile.ZipFile(
                archive,
                "w",
                compression=zipfile.ZIP_DEFLATED,
            ) as output:
                for source in sorted(project.rglob("*")):
                    relative = source.relative_to(project)
                    if not source.is_file() or "target" in relative.parts:
                        continue
                    output.write(
                        source,
                        (Path(project.name) / relative).as_posix(),
                    )

            fake_llm = DeterministicProjectDistillerLLM()
            status, interpretation, rows, download = run_project_distillation(
                str(archive),
                project_root=Path(temporary),
                progress=ignore_progress,
                llm_callable=fake_llm,
            )

            self.assertIn("分析完成", status)
            self.assertIn("总类数：71", status)
            self.assertIn("高置信度", status)
            self.assertIn("需人工复核", status)
            self.assertIn("规则无法判断", status)
            self.assertIn("AI 已阅读全部 71 个生产类", interpretation)
            self.assertIn("哪些需要随项目变化", interpretation)
            self.assertIn("哪些通用结构可以复用", interpretation)
            self.assertEqual(71, len(rows))
            self.assertTrue(all(len(row) == 5 for row in rows))
            self.assertTrue(all("：" in row[1] for row in rows))
            self.assertTrue(all(row[2] for row in rows))
            self.assertEqual(
                {"高置信度", "存在分歧，建议人工复核"},
                {row[3] for row in rows},
            )
            self.assertNotIn("未提供", {row[4] for row in rows})
            self.assertIn("人工表未标注", {row[4] for row in rows})
            self.assertEqual(1, len(fake_llm.interpretation_payloads))
            self.assertEqual(
                71,
                sum(len(payload["classes"]) for payload in fake_llm.classification_payloads),
            )
            self.assertTrue(download["interactive"])
            self.assertTrue(Path(download["value"]).is_file())
            self.assertEqual("skeleton-template.v1.json", Path(download["value"]).name)
            template = json.loads(Path(download["value"]).read_text(encoding="utf-8"))
            self.assertEqual("1.0", template["templateVersion"])


if __name__ == "__main__":
    unittest.main()
