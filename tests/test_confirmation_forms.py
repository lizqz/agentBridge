from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from ir_pipeline.confirmation import (
    finalize_pending_group,
    pending_choices,
    pending_rows,
    reconcile_pending_confirmations,
)
from ir_pipeline.validation import validate_group, validate_predecision_ir
from webapp.confirmation_forms import (
    CHARACTER_ENCODINGS,
    CIPHERTEXT_ENCODINGS,
    CODE_SCOPES,
    CODE_SET_ROLES,
    CRYPTO_MODES,
    CRYPTO_SCHEMES,
    ENTRY_TYPES,
    FIELD_ITEM_TYPES,
    FIELD_TARGET_TYPES,
    HTTP_CONTENT_TYPES,
    MESSAGE_FORMATS,
    REFERENCE_TYPES,
    ROUTING_STRATEGIES,
    SOCKET_FRAMINGS,
    ConfirmationFormError,
    apply_code_table_form,
    apply_communication_form,
    apply_crypto_form,
    apply_field_form,
    apply_transaction_form,
)

ROOT = Path(__file__).resolve().parents[1]
REAL_ARTIFACT = (
    ROOT
    / "generated"
    / "web-runs"
    / "809a67fd7ddc4a148cb11b4ca8e38699"
    / "node1-extraction.json"
)


def real_artifact() -> dict:
    return json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))


class ConfirmationFormTests(unittest.TestCase):
    def setUp(self) -> None:
        artifact = real_artifact()
        self.partial_ir = artifact["partialIr"]
        self.pending = artifact["pendingConfirmations"]
        self.codes = [
            item["transactionCode"] for item in self.partial_ir["transactions"]
        ]

    def test_cross_group_item_is_automatic_and_not_selectable(self) -> None:
        pending = reconcile_pending_confirmations(self.partial_ir, self.pending)

        self.assertEqual(3, len(pending_choices(pending)))
        cross_row = next(
            row for row in pending_rows(pending) if row[2] == "crossGroupValidation"
        )
        self.assertEqual("等待自动校验", cross_row[3])

    def test_all_schema_enums_are_exposed_to_form_controls(self) -> None:
        self.assertEqual(("HTTP", "SOCKET"), ENTRY_TYPES)
        self.assertEqual(
            (
                "STRING",
                "INTEGER",
                "LONG",
                "DECIMAL",
                "BOOLEAN",
                "DATE",
                "DATETIME",
                "OBJECT",
                "ARRAY",
                "BINARY",
            ),
            FIELD_TARGET_TYPES,
        )
        self.assertEqual(
            ("STRING", "INTEGER", "LONG", "DECIMAL", "BOOLEAN", "OBJECT"),
            FIELD_ITEM_TYPES,
        )
        self.assertEqual(("SOURCE", "TARGET"), CODE_SET_ROLES)
        self.assertEqual(("GLOBAL", "TRANSACTION"), CODE_SCOPES)
        self.assertEqual(
            (
                "CONFIG_ITEM",
                "ENVIRONMENT_VARIABLE",
                "SECRET_ALIAS",
                "DEPLOYMENT_PLACEHOLDER",
            ),
            REFERENCE_TYPES,
        )
        self.assertEqual(("NONE", "ENVELOPE_SM2_SM4", "STATIC_SM4_ECB"), CRYPTO_SCHEMES)
        self.assertEqual(
            ("NONE", "ECB", "CBC", "GCM", "PLATFORM_DEFAULT"), CRYPTO_MODES
        )
        self.assertEqual(
            ("NONE", "BASE64", "HEX", "PLATFORM_DEFAULT"),
            CIPHERTEXT_ENCODINGS,
        )
        self.assertEqual(("JSON", "XML"), MESSAGE_FORMATS)
        self.assertEqual(("UTF-8", "GBK"), CHARACTER_ENCODINGS)
        self.assertEqual(
            ("METHOD_LEVEL", "TRANSACTION_CODE", "DIRECT_MANAGER"),
            ROUTING_STRATEGIES,
        )
        self.assertEqual(
            ("application/json", "application/xml", "text/xml", "text/plain"),
            HTTP_CONTENT_TYPES,
        )
        self.assertEqual(
            ("LENGTH_PREFIXED", "DELIMITER_TERMINATED", "FIXED_LENGTH"),
            SOCKET_FRAMINGS,
        )

    def test_transaction_form_applies_enum_without_json(self) -> None:
        updated = apply_transaction_form(self.partial_ir, self.codes, "HTTP")

        self.assertEqual(
            {"HTTP"}, {item["entryType"] for item in updated["transactions"]}
        )
        self.assertEqual([], validate_group("transactions", updated["transactions"]))

    def test_field_form_uses_enum_and_preserves_existing_table(self) -> None:
        field = self.partial_ir["fieldTables"][0]["requestFields"][0]
        updated = apply_field_form(
            self.partial_ir,
            "ZJSZ001",
            "REQUEST",
            field["name"],
            field["description"],
            field["type"]["documentType"],
            "STRING",
            field["required"],
            length=15,
            note=field.get("note", ""),
        )

        self.assertEqual(4, len(updated["fieldTables"]))
        self.assertEqual([], validate_group("fieldTables", updated["fieldTables"]))

        array_updated = apply_field_form(
            self.partial_ir,
            "ZJSZ001",
            "REQUEST",
            field["name"],
            field["description"],
            field["type"]["documentType"],
            "ARRAY",
            field["required"],
            item_type="STRING",
            note=field.get("note", ""),
        )
        array_field = array_updated["fieldTables"][0]["requestFields"][0]
        self.assertEqual("ARRAY", array_field["type"]["targetType"])
        self.assertEqual("STRING", array_field["type"]["itemType"])
        self.assertEqual(
            [], validate_group("fieldTables", array_updated["fieldTables"])
        )

    def test_code_table_form_preserves_leading_zero_codes(self) -> None:
        partial_ir = copy.deepcopy(self.partial_ir)
        partial_ir["codeTables"] = []
        updated = apply_code_table_form(
            partial_ir,
            "__new__",
            "DOCUMENT_TYPE_SOURCE",
            "DOCUMENT_TYPE",
            "证件类型",
            "SOURCE",
            "GLOBAL",
            [],
            [["01", "身份证"], ["02", "护照"]],
        )

        self.assertEqual("01", updated["codeTables"][0]["values"][0]["code"])
        self.assertEqual([], validate_group("codeTables", updated["codeTables"]))

        transaction_scoped = apply_code_table_form(
            partial_ir,
            "__new__",
            "DOCUMENT_TYPE_TARGET",
            "DOCUMENT_TYPE_TARGET",
            "目标证件类型",
            "TARGET",
            "TRANSACTION",
            [self.codes[0]],
            [["01", "身份证"]],
        )
        table = transaction_scoped["codeTables"][0]
        self.assertEqual("TARGET", table["codeSetRole"])
        self.assertEqual("TRANSACTION", table["scope"])
        self.assertEqual([self.codes[0]], table["transactionCodes"])

    def test_all_crypto_schemes_build_schema_valid_policies(self) -> None:
        cases = (
            ("NONE", "NONE", "", "", "", None),
            (
                "ENVELOPE_SM2_SM4",
                "BASE64",
                "gjj/peer-public-key",
                "gjj/self-private-key",
                "",
                16,
            ),
            (
                "STATIC_SM4_ECB",
                "HEX",
                "",
                "",
                "gjj/static-sm4-key",
                None,
            ),
        )
        for scheme, encoding, peer, own, static, length in cases:
            with self.subTest(scheme=scheme):
                updated = apply_crypto_form(
                    self.partial_ir,
                    self.codes,
                    "CONFIG_ITEM",
                    "adapter.crypto.enabled",
                    scheme,
                    "CONFIG_ITEM",
                    "adapter.crypto.policy-enabled",
                    "ECB",
                    encoding,
                    "SECRET_ALIAS",
                    peer,
                    own,
                    static,
                    length,
                )
                self.assertEqual(
                    [], validate_group("cryptography", updated["cryptography"])
                )

    def test_crypto_form_rejects_key_literals(self) -> None:
        with self.assertRaisesRegex(ConfirmationFormError, "不能填写真实密钥值"):
            apply_crypto_form(
                self.partial_ir,
                self.codes,
                "CONFIG_ITEM",
                "adapter.crypto.enabled",
                "ENVELOPE_SM2_SM4",
                "CONFIG_ITEM",
                "adapter.crypto.policy-enabled",
                "ECB",
                "BASE64",
                "SECRET_ALIAS",
                "0123456789abcdef0123456789abcdef",
                "gjj/self-private-key",
                "",
                16,
            )

    def test_crypto_form_defers_only_missing_deployment_values(self) -> None:
        updated = apply_crypto_form(
            self.partial_ir,
            self.codes,
            "",
            "",
            "ENVELOPE_SM2_SM4",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            None,
            use_deployment_placeholders=True,
        )

        cryptography = updated["cryptography"]
        self.assertEqual(
            {
                "referenceType": "DEPLOYMENT_PLACEHOLDER",
                "referenceName": "TBD_GLOBAL_CRYPTO_SWITCH",
            },
            cryptography["globalSwitchReference"],
        )
        per_transaction_references = []
        for policy in cryptography["policies"]:
            self.assertEqual("ENVELOPE_SM2_SM4", policy["schemeId"])
            code = policy["transactionCode"]
            self.assertEqual("ECB", policy["algorithms"]["mode"])
            self.assertEqual(
                f"TBD_{code}_CIPHERTEXT_ENCODING",
                policy["ciphertextEncoding"]["referenceName"],
            )
            self.assertEqual(
                f"TBD_{code}_SESSION_KEY_LENGTH_BYTES",
                policy["sessionKey"]["lengthBytes"]["referenceName"],
            )
            self.assertEqual(
                {f"TBD_{code}_PEER_PUBLIC_KEY", f"TBD_{code}_SELF_PRIVATE_KEY"},
                {
                    item["reference"]["referenceName"]
                    for item in policy["keyReferences"]
                },
            )
            per_transaction_references.extend(
                [
                    policy["enabledReference"]["referenceName"],
                    policy["ciphertextEncoding"]["referenceName"],
                    policy["sessionKey"]["lengthBytes"]["referenceName"],
                    *[
                        item["reference"]["referenceName"]
                        for item in policy["keyReferences"]
                    ],
                ]
            )
        self.assertEqual(
            len(per_transaction_references), len(set(per_transaction_references))
        )
        self.assertNotIn("PLATFORM_DEFAULT", json.dumps(cryptography))
        self.assertEqual([], validate_group("cryptography", cryptography))

    def test_crypto_deployment_shortcut_preserves_known_values(self) -> None:
        known = apply_crypto_form(
            self.partial_ir,
            self.codes,
            "CONFIG_ITEM",
            "adapter.crypto.enabled",
            "ENVELOPE_SM2_SM4",
            "CONFIG_ITEM",
            "adapter.crypto.policy-enabled",
            "ECB",
            "BASE64",
            "SECRET_ALIAS",
            "gjj/peer-public-key",
            "gjj/self-private-key",
            "",
            32,
        )
        updated = apply_crypto_form(
            known,
            self.codes,
            "",
            "",
            "ENVELOPE_SM2_SM4",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            None,
            use_deployment_placeholders=True,
        )

        cryptography = updated["cryptography"]
        self.assertEqual(
            "CONFIG_ITEM", cryptography["globalSwitchReference"]["referenceType"]
        )
        for policy in cryptography["policies"]:
            self.assertEqual("ECB", policy["algorithms"]["mode"])
            self.assertEqual("BASE64", policy["ciphertextEncoding"])
            self.assertEqual(32, policy["sessionKey"]["lengthBytes"])
            self.assertEqual(
                {"gjj/peer-public-key", "gjj/self-private-key"},
                {
                    item["reference"]["referenceName"]
                    for item in policy["keyReferences"]
                },
            )
        self.assertNotIn("DEPLOYMENT_PLACEHOLDER", json.dumps(cryptography))
        self.assertEqual([], validate_group("cryptography", cryptography))

    def test_crypto_deployment_shortcut_preserves_each_policy_field(self) -> None:
        partial = copy.deepcopy(self.partial_ir)
        first, second = partial["cryptography"]["policies"][:2]
        first["keyReferences"][0]["reference"] = {
            "referenceType": "SECRET_ALIAS",
            "referenceName": "gjj/zjsz001-peer-public-key",
        }
        second["algorithms"]["mode"] = "GCM"

        updated = apply_crypto_form(
            partial,
            self.codes,
            "",
            "",
            "ENVELOPE_SM2_SM4",
            "",
            "",
            "ECB",
            "",
            "",
            "",
            "",
            "",
            None,
            use_deployment_placeholders=True,
        )

        policies = {
            policy["transactionCode"]: policy
            for policy in updated["cryptography"]["policies"]
        }
        first_code = first["transactionCode"]
        second_code = second["transactionCode"]
        self.assertEqual("ECB", policies[first_code]["algorithms"]["mode"])
        self.assertEqual("GCM", policies[second_code]["algorithms"]["mode"])
        first_references = {
            item["purpose"]: item["reference"]
            for item in policies[first_code]["keyReferences"]
        }
        self.assertEqual(
            "gjj/zjsz001-peer-public-key",
            first_references["PEER_PUBLIC_KEY"]["referenceName"],
        )
        self.assertEqual(
            f"TBD_{first_code}_SELF_PRIVATE_KEY",
            first_references["SELF_PRIVATE_KEY"]["referenceName"],
        )
        self.assertEqual([], validate_group("cryptography", updated["cryptography"]))

    def test_explicit_platform_default_replaces_existing_mode(self) -> None:
        updated = apply_crypto_form(
            self.partial_ir,
            self.codes,
            "",
            "",
            "ENVELOPE_SM2_SM4",
            "",
            "",
            "PLATFORM_DEFAULT",
            "",
            "",
            "",
            "",
            "",
            None,
            use_deployment_placeholders=True,
        )

        for policy in updated["cryptography"]["policies"]:
            self.assertEqual(
                f"TBD_{policy['transactionCode']}_CRYPTO_MODE",
                policy["algorithms"]["mode"]["referenceName"],
            )

    def test_crypto_form_supports_individual_deployment_choices(self) -> None:
        updated = apply_crypto_form(
            self.partial_ir,
            self.codes,
            "DEPLOYMENT_PLACEHOLDER",
            "",
            "STATIC_SM4_ECB",
            "DEPLOYMENT_PLACEHOLDER",
            "",
            "PLATFORM_DEFAULT",
            "PLATFORM_DEFAULT",
            "DEPLOYMENT_PLACEHOLDER",
            "",
            "",
            "",
            None,
        )

        policy = updated["cryptography"]["policies"][0]
        code = policy["transactionCode"]
        self.assertEqual("ECB", policy["algorithms"]["mode"])
        self.assertEqual(
            f"TBD_{code}_CIPHERTEXT_ENCODING",
            policy["ciphertextEncoding"]["referenceName"],
        )
        self.assertEqual(
            f"TBD_{code}_STATIC_SYMMETRIC_KEY",
            policy["keyReferences"][0]["reference"]["referenceName"],
        )
        self.assertEqual(
            [], validate_group("cryptography", updated["cryptography"])
        )

    def test_http_and_socket_forms_build_schema_valid_bindings(self) -> None:
        http = apply_communication_form(
            self.partial_ir,
            self.codes,
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            endpoint_template="/gjj/{transactionCode}",
            content_type="application/json",
        )
        self.assertEqual([], validate_group("communications", http["communications"]))

        framing_cases = (
            ("LENGTH_PREFIXED", {"length_header_bytes": 4}),
            ("DELIMITER_TERMINATED", {"delimiter": "|"}),
            ("FIXED_LENGTH", {"fixed_length_bytes": 1024}),
        )
        for framing, framing_values in framing_cases:
            with self.subTest(framing=framing):
                socket = apply_communication_form(
                    self.partial_ir,
                    self.codes,
                    "SOCKET",
                    "JSON",
                    "UTF-8",
                    "TRANSACTION_CODE",
                    framing=framing,
                    transaction_code_field="JYLSH",
                    **framing_values,
                )
                self.assertEqual(
                    [], validate_group("communications", socket["communications"])
                )

    def test_blank_http_endpoint_uses_a_unique_default_for_each_transaction(self) -> None:
        updated = apply_communication_form(
            self.partial_ir,
            self.codes,
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            endpoint_template="   ",
            content_type="application/json",
        )

        self.assertEqual(
            [f"/gjj/{code.lower()}" for code in self.codes],
            [item["http"]["endpointPath"] for item in updated["communications"]],
        )
        self.assertEqual(
            [], validate_group("communications", updated["communications"])
        )

    def test_direct_manager_allows_a_shared_endpoint_for_multiple_transactions(
        self,
    ) -> None:
        updated = apply_communication_form(
            self.partial_ir,
            self.codes,
            "HTTP",
            "JSON",
            "UTF-8",
            "DIRECT_MANAGER",
            endpoint_template="/gjj/shared",
            content_type="application/json",
        )

        self.assertEqual(
            ["/gjj/shared"] * len(self.codes),
            [item["http"]["endpointPath"] for item in updated["communications"]],
        )
        self.assertTrue(
            all(
                item["routingStrategy"] == "DIRECT_MANAGER"
                for item in updated["communications"]
            )
        )
        self.assertEqual(
            [], validate_group("communications", updated["communications"])
        )

    def test_communication_form_preserves_unselected_codes_in_shared_binding(
        self,
    ) -> None:
        first, second = self.codes[:2]
        partial_ir = copy.deepcopy(self.partial_ir)
        shared = {
            "communicationId": "SHARED_HTTP",
            "transactionCodes": [first, second],
            "entryType": "HTTP",
            "messageFormat": "JSON",
            "characterEncoding": "UTF-8",
            "routingStrategy": "METHOD_LEVEL",
            "http": {
                "method": "POST",
                "endpointPath": "/legacy/shared",
                "contentType": "application/json",
            },
        }
        partial_ir["communications"] = [shared]

        updated = apply_communication_form(
            partial_ir,
            [first],
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            endpoint_template="/new/first",
            content_type="application/json",
        )

        preserved = next(
            item
            for item in updated["communications"]
            if item["communicationId"] == "SHARED_HTTP"
        )
        replacement = next(
            item
            for item in updated["communications"]
            if item["communicationId"] == f"{first}_COMMUNICATION"
        )
        self.assertEqual([second], preserved["transactionCodes"])
        self.assertEqual("/legacy/shared", preserved["http"]["endpointPath"])
        self.assertEqual([first], replacement["transactionCodes"])
        self.assertEqual("/new/first", replacement["http"]["endpointPath"])

    def test_real_pending_flow_auto_removes_cross_validation(self) -> None:
        partial_ir = copy.deepcopy(self.partial_ir)
        pending = reconcile_pending_confirmations(partial_ir, self.pending)

        partial_ir = apply_transaction_form(partial_ir, self.codes, "HTTP")
        pending = finalize_pending_group(partial_ir, pending, "transactions")
        self.assertIn("crossGroupValidation", {item["taskId"] for item in pending})

        partial_ir = apply_crypto_form(
            partial_ir,
            self.codes,
            "CONFIG_ITEM",
            "adapter.crypto.enabled",
            "ENVELOPE_SM2_SM4",
            "CONFIG_ITEM",
            "adapter.crypto.policy-enabled",
            "ECB",
            "BASE64",
            "SECRET_ALIAS",
            "gjj/peer-public-key",
            "gjj/self-private-key",
            "",
            16,
        )
        pending = finalize_pending_group(partial_ir, pending, "cryptography")

        partial_ir = apply_communication_form(
            partial_ir,
            self.codes,
            "HTTP",
            "JSON",
            "UTF-8",
            "METHOD_LEVEL",
            endpoint_template="",
            content_type="application/json",
        )
        pending = finalize_pending_group(partial_ir, pending, "communications")

        self.assertEqual([], pending)
        self.assertEqual([], validate_predecision_ir(partial_ir))
        self.assertEqual(
            [f"/gjj/{code.lower()}" for code in self.codes],
            [item["http"]["endpointPath"] for item in partial_ir["communications"]],
        )


if __name__ == "__main__":
    unittest.main()
