from __future__ import annotations

import unittest

from project_distiller.ai_analysis import AIAnalysisResult, AIClassDecision
from project_distiller.models import ClassResult
from project_distiller.service import _merge_layer_results


class ProjectDistillerMergeTests(unittest.TestCase):
    @staticmethod
    def _rule_result(
        class_name: str,
        layer: str,
        rationale: str = "规则依据",
    ) -> ClassResult:
        return ClassResult(
            class_name=class_name,
            layer=layer,
            rationale=rationale,
            confidence_status="确定",
            human_annotation="未提供",
            source_file=f"{class_name.rsplit('.', 1)[-1]}.java",
        )

    def test_timed_out_class_falls_back_to_rule_layer(self):
        rule_results = [self._rule_result("demo.A", "config")]
        ai_analysis = AIAnalysisResult(
            decisions={},
            batch_count=1,
            failed_classes={"demo.A": "LLM 请求失败：Request timed out."},
        )

        merged = _merge_layer_results(rule_results, ai_analysis)

        self.assertEqual("config", merged[0].ai_layer)
        self.assertEqual("AI 未分析（超时）", merged[0].verification_status)
        self.assertIn("规则核验层级", merged[0].ai_rationale)
        self.assertIn("timed out", merged[0].ai_rationale)

    def test_non_timeout_failure_is_labelled_without_timeout_suffix(self):
        rule_results = [self._rule_result("demo.A", "entry")]
        ai_analysis = AIAnalysisResult(
            decisions={},
            batch_count=1,
            failed_classes={"demo.A": "验证失败"},
        )

        merged = _merge_layer_results(rule_results, ai_analysis)

        self.assertEqual("AI 未分析", merged[0].verification_status)
        self.assertEqual("entry", merged[0].ai_layer)

    def test_ai_decision_still_drives_verification_status(self):
        rule_results = [self._rule_result("demo.A", "config")]
        ai_analysis = AIAnalysisResult(
            decisions={
                "demo.A": AIClassDecision(
                    class_name="demo.A",
                    layer="adaptation",
                    rationale="AI 判断为适配职责",
                )
            },
            batch_count=1,
        )

        merged = _merge_layer_results(rule_results, ai_analysis)

        self.assertEqual("adaptation", merged[0].ai_layer)
        self.assertEqual("存在分歧，建议人工复核", merged[0].verification_status)
        self.assertEqual("AI 判断为适配职责", merged[0].ai_rationale)


if __name__ == "__main__":
    unittest.main()