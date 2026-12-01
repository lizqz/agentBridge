from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from ir_pipeline.decision import canonical_crypto_family
from ir.validate_ir import semantic_errors

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "ir" / "interface-adapter-ir.schema.json"
EXAMPLE_PATH = ROOT / "ir" / "example-ir.json"

ENABLED = {"referenceType": "CONFIG_ITEM", "referenceName": "adapter.crypto.enabled"}


class CryptoSchemaExtensionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(cls.schema)
        cls.validator = Draft202012Validator(cls.schema)
        cls.base = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))

    def _with_policy(self, policy: dict):
        ir = copy.deepcopy(self.base)
        ir["cryptography"]["policies"] = [policy]
        return ir

    def _errors(self, ir: dict) -> list[str]:
        return [error.message for error in self.validator.iter_errors(ir)]

    def _symmetric_policy(self, **algo_overrides) -> dict:
        algorithms = {
            "keyTransport": "NONE",
            "payloadCipher": "AES",
            "mode": "GCM",
            "signature": "NONE",
            "padding": "NoPadding",
            "digest": "NONE",
        }
        algorithms.update(algo_overrides)
        return {
            "transactionCode": self.base["transactions"][0]["transactionCode"],
            "schemeId": "SYMMETRIC",
            "enabledReference": ENABLED,
            "algorithms": algorithms,
            "ciphertextEncoding": "BASE64",
            "keyReferences": [
                {
                    "purpose": "STATIC_SYMMETRIC_KEY",
                    "reference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": "adapter.region.crypto.aes-key",
                    },
                }
            ],
            "keyLengthBytes": 32,
            "ivPolicy": "RANDOM_PER_MESSAGE",
            "envelopeScope": "FIELD",
        }

    def _envelope_policy(self) -> dict:
        return {
            "transactionCode": self.base["transactions"][0]["transactionCode"],
            "schemeId": "ENVELOPE",
            "enabledReference": ENABLED,
            "algorithms": {
                "keyTransport": "SM2",
                "payloadCipher": "SM4",
                "mode": "CBC",
                "signature": "NONE",
                "padding": "PKCS5",
                "digest": "NONE",
            },
            "ciphertextEncoding": "HEX",
            "keyReferences": [
                {
                    "purpose": "PEER_PUBLIC_KEY",
                    "reference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": "adapter.region.crypto.peer-public-key",
                    },
                },
                {
                    "purpose": "SELF_PRIVATE_KEY",
                    "reference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": "adapter.region.crypto.self-private-key",
                    },
                },
            ],
            "sessionKey": {"perMessage": True, "lengthBytes": 16},
            "ivPolicy": "RANDOM_PER_MESSAGE",
            "envelopeScope": "MESSAGE",
        }

    def test_example_ir_still_valid(self) -> None:
        self.assertEqual([], self._errors(self.base))

    def test_symmetric_scheme_accepts_aes(self) -> None:
        self.assertEqual([], self._errors(self._with_policy(self._symmetric_policy())))

    def test_symmetric_scheme_accepts_triple_des(self) -> None:
        self.assertEqual(
            [],
            self._errors(
                self._with_policy(
                    self._symmetric_policy(payloadCipher="TRIPLE_DES", mode="CBC", padding="PKCS5")
                )
            ),
        )

    def test_envelope_scheme_accepts_standard_ciphers(self) -> None:
        self.assertEqual([], self._errors(self._with_policy(self._envelope_policy())))

    def test_symmetric_rejects_asymmetric_key_transport(self) -> None:
        policy = self._symmetric_policy(keyTransport="SM2")
        self.assertNotEqual([], self._errors(self._with_policy(policy)))

    def test_symmetric_requires_static_key_reference(self) -> None:
        policy = self._symmetric_policy()
        policy["keyReferences"] = []
        self.assertNotEqual([], self._errors(self._with_policy(policy)))

    def test_envelope_requires_session_key(self) -> None:
        policy = self._envelope_policy()
        policy.pop("sessionKey")
        self.assertNotEqual([], self._errors(self._with_policy(policy)))

    def test_envelope_requires_self_private_key(self) -> None:
        policy = self._envelope_policy()
        policy["keyReferences"] = policy["keyReferences"][:1]
        self.assertNotEqual([], self._errors(self._with_policy(policy)))

    def test_canonical_family_mapping(self) -> None:
        self.assertEqual("ENVELOPE", canonical_crypto_family("ENVELOPE_SM2_SM4"))
        self.assertEqual("SYMMETRIC", canonical_crypto_family("STATIC_SM4_ECB"))
        self.assertEqual("ENVELOPE", canonical_crypto_family("envelope"))
        self.assertEqual("SYMMETRIC", canonical_crypto_family("SYMMETRIC"))
        self.assertEqual("NONE", canonical_crypto_family("NONE"))
        self.assertEqual("NONE", canonical_crypto_family(""))


class CryptoMatrixTests(unittest.TestCase):
    """算法矩阵：非法组合必须在 IR 语义校验阶段报错，而不是运行期静默降级。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
        cls.tx = cls.base["transactions"][0]["transactionCode"]

    def _policy(self, **algorithms) -> dict:
        policy = {
            "transactionCode": self.tx,
            "schemeId": "SYMMETRIC",
            "enabledReference": {
                "referenceType": "CONFIG_ITEM",
                "referenceName": "adapter.region.crypto-enabled",
            },
            "algorithms": {
                "keyTransport": "NONE",
                "payloadCipher": "AES",
                "mode": "CBC",
                "padding": "PKCS5",
                "signature": "NONE",
                "digest": "NONE",
            },
            "ciphertextEncoding": "HEX",
            "keyReferences": [
                {
                    "purpose": "STATIC_SYMMETRIC_KEY",
                    "reference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": "adapter.crypto.aes-key",
                    },
                },
                {
                    "purpose": "IV",
                    "reference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": "adapter.crypto.iv",
                    },
                },
            ],
            "keyLengthBytes": 16,
            "ivPolicy": "STATIC_REFERENCE",
        }
        policy["algorithms"].update(algorithms)
        return policy

    def _errors(self, policy: dict) -> list[str]:
        ir = copy.deepcopy(self.base)
        ir["cryptography"]["policies"] = [policy]
        items = ir["generationDecisions"]["regionProfileItems"]
        for index, reference_name in enumerate(
            ("adapter.crypto.aes-key", "adapter.crypto.iv")
        ):
            items.append(
                {
                    "itemName": f"cryptoMatrixRef{index}",
                    "valueType": "STRING",
                    "required": True,
                    "sensitive": True,
                    "reference": {
                        "referenceType": "CONFIG_ITEM",
                        "referenceName": reference_name,
                    },
                    "appliesToTransactions": [self.tx],
                    "description": "算法矩阵测试引用",
                }
            )
        return semantic_errors(ir)

    def test_valid_symmetric_matrix_passes(self) -> None:
        self.assertEqual([], self._errors(self._policy()))

    def test_key_length_must_match_cipher(self) -> None:
        policy = self._policy()
        policy["keyLengthBytes"] = 20
        self.assertTrue(
            any("keyLengthBytes" in error for error in self._errors(policy))
        )

    def test_gcm_requires_no_padding(self) -> None:
        errors = self._errors(self._policy(mode="GCM", padding="PKCS5"))
        self.assertTrue(any("NoPadding" in error for error in errors))

    def test_ecb_rejects_iv_policy(self) -> None:
        policy = self._policy(mode="ECB")
        policy["ivPolicy"] = "RANDOM_PER_MESSAGE"
        self.assertTrue(any("ECB" in error for error in self._errors(policy)))

    def test_cbc_requires_an_iv_source(self) -> None:
        policy = self._policy()
        policy.pop("ivPolicy")
        self.assertTrue(any("IV" in error for error in self._errors(policy)))

    def test_static_iv_policy_requires_iv_reference(self) -> None:
        policy = self._policy()
        policy["keyReferences"] = policy["keyReferences"][:1]
        self.assertTrue(any("purpose=IV" in error for error in self._errors(policy)))


if __name__ == "__main__":
    unittest.main()