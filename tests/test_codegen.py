from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (  # noqa: E402
    CRYPTO_INTEGRATION_TODO,
    generate_crypto_integration_code,
    generate_java_enum,
    load_json_data,
)


class JavaEnumCodegenTests(unittest.TestCase):
    def _real_alignment_fixture(self):
        answers = load_json_data(ROOT / "answer_sxzjlx.json")
        source = [
            {"code": item["reqcode"], "name": item["desc"]} for item in answers
        ]
        results = [
            {
                "src_code": item["code"],
                "src_name": item["name"],
                "matched_code": answer["sxcode"],
                "confidence": 0.95,
                "reason": "名称语义对应",
            }
            for item, answer in zip(source, answers)
        ]
        return {"source_items": source, "results": results}

    def test_generates_lombok_enum_and_unique_constants_from_real_codes(self):
        artifact = self._real_alignment_fixture()
        generated = generate_java_enum(
            artifact,
            class_name="CertificateTypeMapping",
            constant_prefix="CERT_TYPE",
            confidence_threshold=0.8,
        )

        self.assertEqual(18, generated.included_count)
        self.assertEqual(0, generated.pending_count)
        self.assertIn("@Getter", generated.code)
        self.assertIn("@AllArgsConstructor", generated.code)
        self.assertIn("public enum CertificateTypeMapping", generated.code)
        self.assertIn('CERT_TYPE_01("01", "11", "身份证")', generated.code)
        self.assertIn("CERT_TYPE_99_2", generated.code)
        self.assertIn("CERT_TYPE_03_2", generated.code)
        self.assertIn("private final String sourceCode;", generated.code)
        self.assertIn("private final String targetCode;", generated.code)
        self.assertIn("private final String description;", generated.code)

    def test_only_above_threshold_is_active_and_other_rows_are_comments(self):
        artifact = self._real_alignment_fixture()
        artifact["results"][0]["confidence"] = 0.8
        artifact["results"][1]["confidence"] = 0.81
        artifact["results"][2]["confidence"] = 0.99
        artifact["results"][2]["matched_code"] = None

        generated = generate_java_enum(
            artifact,
            class_name="CertificateTypeMapping",
            constant_prefix="CERT_TYPE",
            confidence_threshold=0.8,
        )

        self.assertEqual(16, generated.included_count)
        self.assertEqual(2, generated.pending_count)
        self.assertIn("// 待人工确认：置信度 0.80", generated.code)
        self.assertIn('// CERT_TYPE_01("01", "11", "身份证")', generated.code)
        self.assertNotIn('\n    CERT_TYPE_01("01", "11", "身份证")', generated.code)
        self.assertIn('\n    CERT_TYPE_10("10", "12", "户口簿")', generated.code)
        self.assertIn("// 待人工确认：无目标码，置信度 0.99", generated.code)
        self.assertIn('// CERT_TYPE_02("02", null, "军官证")', generated.code)

    def test_rejects_invalid_identifiers_and_thresholds(self):
        artifact = self._real_alignment_fixture()
        invalid_cases = [
            {"class_name": "9Invalid", "constant_prefix": "CERT", "threshold": 0.8},
            {"class_name": "Valid", "constant_prefix": "bad-name", "threshold": 0.8},
            {"class_name": "Valid", "constant_prefix": "CERT", "threshold": 1.1},
        ]
        for case in invalid_cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                generate_java_enum(
                    artifact,
                    class_name=case["class_name"],
                    constant_prefix=case["constant_prefix"],
                    confidence_threshold=case["threshold"],
                )


class CryptoCodegenPlaceholderTests(unittest.TestCase):
    def test_placeholder_has_stable_interface_and_does_not_raise(self):
        generated = generate_crypto_integration_code(
            "SM4/CBC/PKCS7Padding",
            plaintext_sample='{"name":"张三"}',
            ciphertext_sample="base64-ciphertext",
            class_name="PayloadCryptoAdapter",
        )

        self.assertEqual("pending", generated.status)
        self.assertEqual("", generated.code)
        self.assertEqual(CRYPTO_INTEGRATION_TODO, generated.message)
        self.assertIn("需要真实报文样例作测试台", generated.message)


if __name__ == "__main__":
    unittest.main()
