from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from typing import Any

from ir_pipeline.confirmation import (
    finalize_pending_group,
    reconcile_pending_confirmations,
)
from webapp.app import build_app
from webapp.confirmation_forms import apply_crypto_form
from webapp.guided_confirmation import (
    GUIDED_FIELD_SPECS,
    GuidedConfirmationError,
    group_field_specs,
    prepare_crypto_guidance,
    prepare_group_guidance,
    render_crypto_guidance_summary,
    render_group_guidance_summary,
    validated_crypto_guidance_values,
    validated_group_guidance_values,
)

ROOT = Path(__file__).resolve().parents[1]
REAL_ARTIFACT = (
    ROOT
    / "generated"
    / "web-runs"
    / "809a67fd7ddc4a148cb11b4ca8e38699"
    / "node1-extraction.json"
)


EXPECTED_GROUP_FIELDS = {
    "transactions": {"selectedTransactions", "entryType"},
    "fieldTables": {
        "transactionCode",
        "direction",
        "fieldName",
        "description",
        "documentType",
        "targetType",
        "required",
        "length",
        "precision",
        "scale",
        "itemType",
        "note",
        "codeDimension",
        "formatHint",
        "createEmptyTable",
    },
    "codeTables": {
        "selectedTable",
        "codeSetId",
        "dimensionName",
        "dimensionDescription",
        "codeSetRole",
        "scope",
        "selectedTransactions",
        "values",
    },
    "cryptography": {
        "selectedTransactions",
        "globalReferenceType",
        "globalReferenceName",
        "schemeId",
        "enabledReferenceType",
        "enabledReferenceName",
        "mode",
        "ciphertextEncoding",
        "keyReferenceType",
        "peerPublicKeyName",
        "selfPrivateKeyName",
        "staticSymmetricKeyName",
        "sessionKeyLength",
        "useDeploymentPlaceholders",
    },
    "communications": {
        "selectedTransactions",
        "entryType",
        "messageFormat",
        "characterEncoding",
        "routingStrategy",
        "endpointTemplate",
        "contentType",
        "framing",
        "transactionCodeField",
        "lengthHeaderBytes",
        "delimiter",
        "fixedLengthBytes",
    },
}


class GuidedGroupConfirmationTests(unittest.TestCase):
    def setUp(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        self.partial_ir = artifact["partialIr"]
        self.pending = artifact["pendingConfirmations"]
        self.codes = [
            item["transactionCode"] for item in self.partial_ir["transactions"]
        ]

    def test_registry_covers_every_existing_form_value_with_specific_guidance(
        self,
    ) -> None:
        self.assertEqual(set(EXPECTED_GROUP_FIELDS), set(GUIDED_FIELD_SPECS))
        for group, expected_fields in EXPECTED_GROUP_FIELDS.items():
            with self.subTest(group=group):
                specs = group_field_specs(group)
                self.assertEqual(expected_fields, {spec.key for spec in specs})
                for spec in specs:
                    self.assertGreaterEqual(len(spec.question), 10)
                    self.assertGreaterEqual(len(spec.impact), 20)
                    self.assertTrue(spec.path)
                    self.assertIn(
                        spec.kind,
                        {
                            "enum",
                            "string",
                            "int",
                            "int_or_enum",
                            "bool",
                            "list",
                            "table",
                        },
                    )
                    contract = spec.ai_constraint()
                    self.assertEqual(spec.kind, contract["type"])
                    if spec.kind == "enum":
                        self.assertGreaterEqual(len(contract["allowedValues"]), 2)

    def test_preset_group_preview_is_read_only_and_does_not_call_ai(self) -> None:
        before_ir = copy.deepcopy(self.partial_ir)
        before_pending = copy.deepcopy(self.pending)
        calls: list[list[dict[str, str]]] = []

        def fail_if_called(messages: list[dict[str, str]]) -> dict[str, Any]:
            calls.append(messages)
            raise AssertionError("preset answers must not call AI")

        values = {
            "selectedTransactions": self.codes,
            "entryType": "HTTP",
            "messageFormat": "JSON",
            "characterEncoding": "UTF-8",
            "routingStrategy": "METHOD_LEVEL",
            "endpointTemplate": "/gjj/{transactionCode}",
            "contentType": "application/json",
            "framing": None,
        }
        active = [
            "selectedTransactions",
            "entryType",
            "messageFormat",
            "characterEncoding",
            "routingStrategy",
            "endpointTemplate",
            "contentType",
        ]
        draft = prepare_group_guidance(
            "communications",
            values,
            {},
            self.partial_ir,
            self.pending,
            active_fields=active,
            llm_callable=fail_if_called,
        )

        self.assertEqual([], calls)
        self.assertEqual(before_ir, self.partial_ir)
        self.assertEqual(before_pending, self.pending)
        self.assertEqual([], draft["used_ai_fields"])
        self.assertEqual(active, draft["active_fields"])
        self.assertIn("framing", draft["values"])
        summary = render_group_guidance_summary(draft)
        self.assertIn("communications[*].messageFormat", summary)
        self.assertIn("确认后才会真正写入 IR", summary)
        self.assertNotIn("AI 已把你的文字描述转换", summary)
        self.assertEqual(
            draft["values"],
            validated_group_guidance_values(
                draft, "communications", self.partial_ir, self.pending
            ),
        )

    def test_empty_transaction_scope_uses_the_user_question(self) -> None:
        for group, question in (
            ("transactions", "这次入口确认适用于哪些交易"),
            ("cryptography", "这套加密策略适用于哪些交易"),
            ("communications", "这套通讯配置适用于哪些交易"),
        ):
            with self.subTest(group=group):
                with self.assertRaises(GuidedConfirmationError) as raised:
                    prepare_group_guidance(
                        group,
                        {"selectedTransactions": []},
                        {},
                        self.partial_ir,
                        self.pending,
                        active_fields=["selectedTransactions"],
                    )
                message = str(raised.exception)
                self.assertIn("请至少选择 1 项", message)
                self.assertIn(question, message)
                self.assertNotIn("selectedTransactions", message)

    def test_ai_converts_string_enum_integer_and_boolean_with_strict_types(
        self,
    ) -> None:
        seen_contracts: list[dict[str, Any]] = []

        def fake_ai(messages: list[dict[str, str]]) -> dict[str, Any]:
            request = json.loads(messages[1]["content"])
            seen_contracts.append(request["fieldContracts"])
            return {
                "requestId": request["requestId"],
                "results": [
                    {"field": "fieldName", "value": "DKJE"},
                    {"field": "targetType", "value": "DECIMAL"},
                    {"field": "required", "value": True},
                    {"field": "precision", "value": 18},
                    {"field": "scale", "value": 2},
                ],
            }

        draft = prepare_group_guidance(
            "fieldTables",
            {
                "fieldName": "",
                "targetType": None,
                "required": False,
                "precision": None,
                "scale": None,
            },
            {
                "fieldName": "贷款金额字段，名字是 DKJE",
                "targetType": "这是带小数的金额",
                "required": "文档说必须传",
                "precision": "总共十八位",
                "scale": "小数点后两位",
            },
            self.partial_ir,
            self.pending,
            active_fields=["fieldName", "targetType", "required", "precision", "scale"],
            llm_callable=fake_ai,
        )

        self.assertEqual("string", seen_contracts[0]["fieldName"]["type"])
        self.assertEqual(
            _FIELD_TARGET_VALUES,
            set(seen_contracts[0]["targetType"]["allowedValues"]),
        )
        self.assertEqual(0, seen_contracts[0]["scale"]["minimum"])
        self.assertEqual(
            {
                "fieldName": "DKJE",
                "targetType": "DECIMAL",
                "required": True,
                "precision": 18,
                "scale": 2,
            },
            draft["values"],
        )
        self.assertEqual(
            ["fieldName", "targetType", "required", "precision", "scale"],
            draft["used_ai_fields"],
        )
        self.assertIn(
            "AI 已把你的文字描述转换为结构化字段值",
            render_group_guidance_summary(draft),
        )

    def test_ai_converts_list_and_table_to_program_owned_shape(self) -> None:
        def fake_ai(messages: list[dict[str, str]]) -> dict[str, Any]:
            request = json.loads(messages[1]["content"])
            return {
                "requestId": request["requestId"],
                "results": [
                    {"field": "selectedTransactions", "value": self.codes[:2]},
                    {
                        "field": "values",
                        "value": [
                            {"code": "01", "meaning": "正常"},
                            {"code": "02", "meaning": "关闭"},
                        ],
                    },
                ],
            }

        draft = prepare_group_guidance(
            "codeTables",
            {},
            {
                "selectedTransactions": "只用于前两笔交易",
                "values": "01 是正常，02 是关闭",
            },
            self.partial_ir,
            self.pending,
            active_fields=["selectedTransactions", "values"],
            llm_callable=fake_ai,
        )

        self.assertEqual(self.codes[:2], draft["values"]["selectedTransactions"])
        self.assertEqual([["01", "正常"], ["02", "关闭"]], draft["values"]["values"])

    def test_ai_wrong_json_type_retries_and_fails_visibly(self) -> None:
        calls: list[dict[str, Any]] = []

        def invalid_ai(messages: list[dict[str, str]]) -> dict[str, Any]:
            request = json.loads(messages[1]["content"])
            calls.append(request)
            return {
                "requestId": request["requestId"],
                "results": [{"field": "sessionKeyLength", "value": "16"}],
            }

        with self.assertRaisesRegex(
            GuidedConfirmationError, "AI 无法.*sessionKeyLength 必须是整数"
        ):
            prepare_group_guidance(
                "cryptography",
                {},
                {"sessionKeyLength": "十六个字节"},
                self.partial_ir,
                self.pending,
                active_fields=["sessionKeyLength"],
                llm_callable=invalid_ai,
                max_attempts=2,
            )

        self.assertEqual(2, len(calls))
        self.assertIn("previousValidationErrors", calls[1])
        self.assertEqual(
            "int_or_enum", calls[1]["fieldContracts"]["sessionKeyLength"]["type"]
        )

    def test_related_ir_or_pending_change_makes_draft_stale(self) -> None:
        draft = prepare_group_guidance(
            "transactions",
            {"selectedTransactions": self.codes, "entryType": "HTTP"},
            {},
            self.partial_ir,
            self.pending,
        )
        changed_ir = copy.deepcopy(self.partial_ir)
        changed_ir["transactions"][0]["transactionName"] += "（已修改）"
        with self.assertRaisesRegex(GuidedConfirmationError, "预览已经过期"):
            validated_group_guidance_values(
                draft, "transactions", changed_ir, self.pending
            )

        changed_pending = copy.deepcopy(self.pending)
        transaction_pending = next(
            item for item in changed_pending if item["taskId"] == "transactions"
        )
        transaction_pending["reason"] = "新的待确认原因"
        with self.assertRaisesRegex(GuidedConfirmationError, "预览已经过期"):
            validated_group_guidance_values(
                draft, "transactions", self.partial_ir, changed_pending
            )

    def test_unrelated_pending_order_or_reason_does_not_stale_group_draft(self) -> None:
        draft = prepare_group_guidance(
            "transactions",
            {"selectedTransactions": self.codes, "entryType": "HTTP"},
            {},
            self.partial_ir,
            self.pending,
        )
        changed = list(reversed(copy.deepcopy(self.pending)))
        crypto_pending = next(
            item for item in changed if item["taskId"] == "cryptography"
        )
        crypto_pending["reason"] = "只修改了另一个分组"

        values = validated_group_guidance_values(
            draft, "transactions", self.partial_ir, changed
        )
        self.assertEqual("HTTP", values["entryType"])


_FIELD_TARGET_VALUES = {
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
}


class GuidedCryptoConfirmationTests(unittest.TestCase):
    def test_gradio_app_contains_the_two_stage_guided_controls(self) -> None:
        app = build_app()
        rendered_config = repr(app.config)

        for expected_text in (
            "加密时每一组数据应该如何衔接？",
            "配置元数据（快速核对）",
            "密文编码",
            "Type something...",
            "生成确认预览",
            "返回修改",
            "确认并写入 IR",
            "_prepare_crypto_confirmation_preview",
            "_confirm_crypto_guidance",
        ):
            self.assertIn(expected_text, rendered_config)
        self.assertNotIn("二进制密文放进接口报文时", rendered_config)

    def test_preset_preview_does_not_call_ai(self) -> None:
        calls: list[list[dict[str, str]]] = []

        def fail_if_called(messages: list[dict[str, str]]) -> dict[str, Any]:
            calls.append(messages)
            raise AssertionError("preset answers must not call AI")

        draft = prepare_crypto_guidance(
            "ENVELOPE_SM2_SM4",
            "CBC",
            "",
            "HEX",
            "",
            llm_callable=fail_if_called,
        )

        self.assertEqual([], calls)
        self.assertEqual(
            ("CBC", "HEX"), validated_crypto_guidance_values(draft, "ENVELOPE_SM2_SM4")
        )
        self.assertEqual([], draft["used_ai_fields"])
        summary = render_crypto_guidance_summary(draft)
        self.assertIn("我理解你的意思是“采用 CBC 分组模式”", summary)
        self.assertIn("cryptography.policies[*].algorithms.mode", summary)
        self.assertIn("cryptography.policies[*].ciphertextEncoding", summary)
        self.assertNotIn("AI 已把你的文字描述转换", summary)

    def test_free_text_is_mapped_by_ai_to_existing_enum_values(self) -> None:
        calls: list[list[dict[str, str]]] = []

        def fake_ai(messages: list[dict[str, str]]) -> dict[str, Any]:
            calls.append(messages)
            request = json.loads(messages[1]["content"])
            self.assertEqual(
                {
                    "mode": "要带密文完整性校验的模式",
                    "ciphertextEncoding": "用十六进制字符串传输",
                },
                request["userAnswers"],
            )
            return {
                "requestId": request["requestId"],
                "results": [
                    {"field": "mode", "value": "GCM"},
                    {"field": "ciphertextEncoding", "value": "HEX"},
                ],
            }

        draft = prepare_crypto_guidance(
            "ENVELOPE_SM2_SM4",
            None,
            "要带密文完整性校验的模式",
            None,
            "用十六进制字符串传输",
            llm_callable=fake_ai,
        )

        self.assertEqual(1, len(calls))
        self.assertEqual(
            ("GCM", "HEX"), validated_crypto_guidance_values(draft, "ENVELOPE_SM2_SM4")
        )
        self.assertEqual(["ciphertextEncoding", "mode"], draft["used_ai_fields"])
        self.assertIn(
            "AI 已把你的文字描述转换为结构化选项",
            render_crypto_guidance_summary(draft),
        )

    def test_illegal_ai_enum_retries_then_fails_visibly(self) -> None:
        calls: list[list[dict[str, str]]] = []

        def invalid_ai(messages: list[dict[str, str]]) -> dict[str, Any]:
            calls.append(messages)
            request = json.loads(messages[1]["content"])
            if len(calls) == 2:
                self.assertIn("previousValidationErrors", request)
                self.assertIn(
                    "Schema 不允许的值", request["previousValidationErrors"][0]
                )
            return {
                "requestId": request["requestId"],
                "results": [{"field": "mode", "value": "CTR"}],
            }

        with self.assertRaisesRegex(
            GuidedConfirmationError,
            "AI 无法把自由文本转换为可确认选项.*CTR",
        ):
            prepare_crypto_guidance(
                "ENVELOPE_SM2_SM4",
                None,
                "我想用 CTR",
                "BASE64",
                "",
                llm_callable=invalid_ai,
                max_attempts=2,
            )

        self.assertEqual(2, len(calls))

    def test_preview_does_not_mutate_ir_or_pending_confirmations(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        partial_ir = artifact["partialIr"]
        pending = artifact["pendingConfirmations"]
        before_ir = copy.deepcopy(partial_ir)
        before_pending = copy.deepcopy(pending)

        draft = prepare_crypto_guidance("ENVELOPE_SM2_SM4", "CBC", "", "HEX", "")
        render_crypto_guidance_summary(draft)

        self.assertEqual(before_ir, partial_ir)
        self.assertEqual(before_pending, pending)

    def test_second_confirmation_uses_existing_write_and_finalize_path(self) -> None:
        artifact = json.loads(REAL_ARTIFACT.read_text(encoding="utf-8"))
        partial_ir = artifact["partialIr"]
        pending = reconcile_pending_confirmations(
            partial_ir, artifact["pendingConfirmations"]
        )
        codes = [item["transactionCode"] for item in partial_ir["transactions"]]
        before_ir = copy.deepcopy(partial_ir)
        before_pending = copy.deepcopy(pending)

        draft = prepare_crypto_guidance("ENVELOPE_SM2_SM4", "CBC", "", "HEX", "")
        mode, encoding = validated_crypto_guidance_values(draft, "ENVELOPE_SM2_SM4")

        # Preview validation is read-only; only this existing form path writes IR.
        self.assertEqual(before_ir, partial_ir)
        self.assertEqual(before_pending, pending)
        updated = apply_crypto_form(
            partial_ir,
            codes,
            "CONFIG_ITEM",
            "adapter.crypto.enabled",
            "ENVELOPE_SM2_SM4",
            "CONFIG_ITEM",
            "adapter.crypto.policy-enabled",
            mode,
            encoding,
            "SECRET_ALIAS",
            "gjj/peer-public-key",
            "gjj/self-private-key",
            "",
            16,
        )
        remaining = finalize_pending_group(updated, pending, "cryptography")

        self.assertEqual(before_ir, partial_ir)
        self.assertTrue(
            all(
                policy["algorithms"]["mode"] == "CBC"
                and policy["ciphertextEncoding"] == "HEX"
                for policy in updated["cryptography"]["policies"]
            )
        )
        self.assertNotIn("cryptography", {item["taskId"] for item in remaining})

    def test_none_scheme_uses_fixed_values_without_ai(self) -> None:
        def fail_if_called(_messages: list[dict[str, str]]) -> dict[str, Any]:
            raise AssertionError("NONE scheme must not call AI")

        draft = prepare_crypto_guidance(
            "NONE",
            None,
            "忽略这段文字",
            None,
            "忽略这段文字",
            llm_callable=fail_if_called,
        )

        self.assertEqual(
            ("NONE", "NONE"), validated_crypto_guidance_values(draft, "NONE")
        )

    def test_static_sm4_forces_ecb_and_only_ai_maps_custom_encoding(self) -> None:
        seen_user_answers: list[dict[str, str]] = []

        def fake_ai(messages: list[dict[str, str]]) -> dict[str, Any]:
            request = json.loads(messages[1]["content"])
            seen_user_answers.append(request["userAnswers"])
            return {
                "requestId": request["requestId"],
                "results": [{"field": "ciphertextEncoding", "value": "BASE64"}],
            }

        draft = prepare_crypto_guidance(
            "STATIC_SM4_ECB",
            None,
            "我想改成 CBC",
            None,
            "按常见的 base64 字符串传输",
            llm_callable=fake_ai,
        )

        self.assertEqual(
            [{"ciphertextEncoding": "按常见的 base64 字符串传输"}],
            seen_user_answers,
        )
        self.assertEqual(
            ("ECB", "BASE64"), validated_crypto_guidance_values(draft, "STATIC_SM4_ECB")
        )

    def test_stale_draft_is_rejected_after_scheme_change(self) -> None:
        draft = prepare_crypto_guidance("ENVELOPE_SM2_SM4", "CBC", "", "HEX", "")

        with self.assertRaisesRegex(GuidedConfirmationError, "加密方案已变化"):
            validated_crypto_guidance_values(draft, "STATIC_SM4_ECB")


if __name__ == "__main__":
    unittest.main()
