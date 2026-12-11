from __future__ import annotations

import copy
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from docx import Document

from core.docparse import parse_docx
from ir_engine.common import load_json
from ir_pipeline.decision import choose_from_enum, decide_complete_ir
from ir_pipeline.document import (
    REDACTED,
    _section_transaction_code,
    load_document_evidence,
)
from ir_pipeline.extractor import (
    PROMPT_VERSION,
    _apply_reference_fields,
    _arbitrate_transactions,
    _enrich_field_semantics,
    _field_error_pendings,
    _ground_field_table,
    _reconcile_field_tables,
    _section_references,
    _shared_definition_codes,
    _shared_payload_definitions,
    _structured_socket_binding,
    extract_document_to_ir,
    infer_target_type,
)
from ir_pipeline.validation import (
    detect_natural_language_conflicts,
    validate_complete_ir,
    validate_group,
    validate_predecision_ir,
    validate_protocol_evidence,
)

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = ROOT / "ir" / "example-interface-document.md"
EXAMPLE_IR = ROOT / "ir" / "example-ir.json"
REAL_DOCX = ROOT / "公积金冲还商业贷款接口文档(4).docx"


def extraction_responses() -> dict[str, dict[str, Any]]:
    ir = load_json(EXAMPLE_IR)
    raw_field_table = copy.deepcopy(ir["fieldTables"][0])
    for field in [
        *raw_field_table["requestFields"],
        *raw_field_table["responseFields"],
    ]:
        field["type"] = {"documentType": field["type"]["documentType"]}
    return {
        "transactions": {"transactions": ir["transactions"]},
        "fieldTables:TX_A": {"fieldTable": raw_field_table},
        "fieldSemantics": {"fields": []},
        "codeTables": {"codeTables": ir["codeTables"]},
        "cryptography": {"cryptography": ir["cryptography"]},
        "communications": {"communications": ir["communications"]},
    }


class RoutedFakeLLM:
    def __init__(self, overrides: dict[str, list[Any]] | None = None) -> None:
        self.responses = extraction_responses()
        self.overrides = overrides or {}
        self.messages: list[list[dict[str, str]]] = []
        self.counts: dict[str, int] = {}

    def __call__(self, messages: list[dict[str, str]]) -> Any:
        self.messages.append(messages)
        match = re.search(r"\[IR_NARROW_TASK:([^\]]+)]", messages[0]["content"])
        if not match:
            raise AssertionError("prompt missing narrow task id")
        task_id = match.group(1)
        index = self.counts.get(task_id, 0)
        self.counts[task_id] = index + 1
        overrides = self.overrides.get(task_id, [])
        if index < len(overrides):
            return overrides[index]
        return copy.deepcopy(self.responses[task_id])


class IrExtractionPipelineTests(unittest.TestCase):
    def test_documents_without_interface_contract_fail_preflight_without_llm(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "network-plan.docx"
            document = Document()
            document.add_heading("银行网络切换方案", level=1)
            document.add_paragraph("生产环境配置主备专线和路由策略。")
            document.add_paragraph("请各家银行按计划完成上线切换。")
            document.save(path)

            artifact = extract_document_to_ir(
                path,
                llm_callable=lambda _messages: (_ for _ in ()).throw(
                    AssertionError("无接口证据的文档不应调用 LLM")
                ),
            )

        self.assertFalse(artifact["complete"])
        self.assertEqual([], artifact["partialIr"]["transactions"])
        self.assertEqual(["transactions"], [
            item["taskId"] for item in artifact["pendingConfirmations"]
        ])
        self.assertIn("未发现可用于接口规范提取", artifact["pendingConfirmations"][0]["reason"])
        self.assertEqual("NO_INTERFACE_EVIDENCE", artifact["semanticConsistencyAudit"]["reasonCode"])

    def test_unrecognized_docx_table_is_scoped_to_its_transaction_fallback(
        self,
    ) -> None:
        calls: dict[str, dict[str, Any]] = {}

        def fake(messages: list[dict[str, str]]) -> Any:
            match = re.search(r"\[IR_NARROW_TASK:([^]]+)]", messages[0]["content"])
            assert match is not None
            task_id = match.group(1)
            evidence_payload = json.loads(messages[1]["content"])["evidence"]
            calls[task_id] = evidence_payload
            if task_id == "fieldTables:HTB102":
                return {
                    "fieldTable": {
                        "transactionCode": "HTB102",
                        "requestFields": [
                            {
                                "name": "bField",
                                "description": "B 字段",
                                "type": {"documentType": "Char(8)"},
                                "required": True,
                            }
                        ],
                        "responseFields": [],
                    }
                }
            if task_id == "codeTables":
                return {"codeTables": []}
            return {"wrong": []}

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.docx"
            document = Document()
            document.add_heading("交易 A（HTB101）", level=1)
            document.add_paragraph("接口代码：HTB101")
            document.add_heading("请求参数", level=2)
            table_a = document.add_table(rows=2, cols=4)
            for cell, value in zip(
                table_a.rows[0].cells,
                ("字段名称", "中文描述", "数据类型", "是否必须"),
            ):
                cell.text = value
            for cell, value in zip(
                table_a.rows[1].cells,
                ("aField", "A 字段", "Char(8)", "true"),
            ):
                cell.text = value

            document.add_heading("交易 B（HTB102）", level=1)
            document.add_paragraph("接口代码：HTB102")
            document.add_heading("请求参数", level=2)
            table_b = document.add_table(rows=2, cols=4)
            for cell, value in zip(
                table_b.rows[0].cells,
                ("属性标识", "业务含义", "格式声明", "必选标志"),
            ):
                cell.text = value
            for cell, value in zip(
                table_b.rows[1].cells,
                ("bField", "B 字段", "Char(8)", "true"),
            ):
                cell.text = value
            document.add_heading("码表", level=1)
            document.save(path)

            artifact = extract_document_to_ir(
                path,
                llm_callable=fake,
                max_attempts=1,
            )

        self.assertNotIn("fieldTables:HTB101", calls)
        self.assertIn("fieldTables:HTB102", calls)
        fallback_tables = calls["fieldTables:HTB102"]["tables"]
        serialized_tables = json.dumps(fallback_tables, ensure_ascii=False)
        self.assertIn("bField", serialized_tables)
        self.assertNotIn("aField", serialized_tables)
        self.assertEqual(
            ["HTB101", "HTB102"],
            [
                table["transactionCode"]
                for table in artifact["partialIr"]["fieldTables"]
            ],
        )

    def test_structured_and_fallback_modes_are_scoped_per_transaction_and_group(
        self,
    ) -> None:
        document_text = """# 交易清单
接口代码：TX_A
接口名称：交易 A
接口代码：TX_B
接口名称：交易 B

# TX_A 请求字段
aField | A 字段 | Char(8) | true | TX_A_ONLY_SENTINEL

# TX_A 响应字段
aResult | A 结果 | Char(8) | false

# TX_B 请求字段
bField | B 字段 | Char(8) | true | TX_B_ONLY_SENTINEL

# TX_B 响应字段
bResult | B 结果 | Char(8) | false

# 码表
CODE_ONLY_SENTINEL
code filler 1
code filler 2
code filler 3
code filler 4
code filler 5
code filler 6

# 加解密约束
CRYPTO_ONLY_SENTINEL
crypto filler 1
crypto filler 2
crypto filler 3
crypto filler 4
crypto filler 5
crypto filler 6

# 通讯与入口
COMM_ONLY_SENTINEL
comm filler 1
comm filler 2
comm filler 3
comm filler 4
comm filler 5
comm filler 6
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.md"
            path.write_text(document_text, encoding="utf-8")
            evidence = replace(
                load_document_evidence(path),
                field_tables=[
                    {
                        "tableIndex": 0,
                        "title": "TX_A 请求字段",
                        "transactionCode": "TX_A",
                        "direction": "request",
                        "headers": [
                            "字段名称",
                            "中文描述",
                            "数据类型",
                            "是否必须",
                        ],
                        "rows": [
                            {
                                "字段名称": "aField",
                                "中文描述": "A 字段",
                                "数据类型": "Char(8)",
                                "是否必须": "true",
                            }
                        ],
                    },
                    {
                        "tableIndex": 1,
                        "title": "TX_A 响应字段",
                        "transactionCode": "TX_A",
                        "direction": "response",
                        "headers": [
                            "字段名称",
                            "中文描述",
                            "数据类型",
                            "是否必须",
                        ],
                        "rows": [
                            {
                                "字段名称": "aResult",
                                "中文描述": "A 结果",
                                "数据类型": "Char(8)",
                                "是否必须": "false",
                            }
                        ],
                    },
                ],
            )
            calls: dict[str, list[dict[str, Any]]] = {}

            def fake(messages: list[dict[str, str]]) -> Any:
                match = re.search(
                    r"\[IR_NARROW_TASK:([^]]+)]", messages[0]["content"]
                )
                assert match is not None
                task_id = match.group(1)
                user_payload = json.loads(messages[1]["content"])
                calls.setdefault(task_id, []).append(user_payload["evidence"])
                if task_id == "fieldTables:TX_B":
                    return {
                        "fieldTable": {
                            "transactionCode": "TX_B",
                            "requestFields": [
                                {
                                    "name": "bField",
                                    "description": "B 字段",
                                    "type": {"documentType": "Char(8)"},
                                    "required": True,
                                }
                            ],
                            "responseFields": [
                                {
                                    "name": "bResult",
                                    "description": "B 结果",
                                    "type": {"documentType": "Char(8)"},
                                    "required": False,
                                }
                            ],
                        }
                    }
                if task_id == "codeTables":
                    return {"codeTables": []}
                return {"wrong": []}

            with patch(
                "ir_pipeline.extractor.load_document_evidence",
                return_value=evidence,
            ):
                artifact = extract_document_to_ir(
                    path,
                    llm_callable=fake,
                    max_attempts=1,
                )

        self.assertEqual(
            {
                "fieldTables:TX_B",
                "codeTables",
                "cryptography",
                "communications",
            },
            set(calls),
        )
        self.assertNotIn("transactions", calls)
        self.assertNotIn("fieldTables:TX_A", calls)
        self.assertEqual(
            ["TX_A", "TX_B"],
            [
                transaction["transactionCode"]
                for transaction in artifact["partialIr"]["transactions"]
            ],
        )
        self.assertEqual(
            ["TX_A", "TX_B"],
            [
                table["transactionCode"]
                for table in artifact["partialIr"]["fieldTables"]
            ],
        )

        field_evidence = calls["fieldTables:TX_B"][0]
        self.assertIn("TX_B_ONLY_SENTINEL", field_evidence["documentText"])
        self.assertNotIn("TX_A_ONLY_SENTINEL", field_evidence["documentText"])
        self.assertNotEqual(evidence.text, field_evidence["documentText"])
        self.assertEqual([], field_evidence["fieldTables"])

        self.assertIn("CODE_ONLY_SENTINEL", calls["codeTables"][0]["documentText"])
        self.assertIn(
            "CRYPTO_ONLY_SENTINEL",
            calls["cryptography"][0]["documentText"],
        )
        self.assertIn(
            "COMM_ONLY_SENTINEL",
            calls["communications"][0]["documentText"],
        )

        field_traces = {
            item["taskId"]: item
            for item in artifact["taskTraces"]
            if item["taskId"].startswith("fieldTables:")
        }
        self.assertEqual(0, field_traces["fieldTables:TX_A"]["attempt"])
        self.assertTrue(field_traces["fieldTables:TX_A"]["passed"])
        self.assertEqual(1, field_traces["fieldTables:TX_B"]["attempt"])
        self.assertTrue(field_traces["fieldTables:TX_B"]["passed"])

    def test_protocol_evidence_baseline_and_three_controlled_mutations(self) -> None:
        artifact = extract_document_to_ir(
            REAL_DOCX,
            llm_callable=lambda _messages: (_ for _ in ()).throw(
                AssertionError("确定性一致性校验不应调用 LLM")
            ),
        )
        evidence = load_document_evidence(REAL_DOCX)

        baseline = artifact["consistencyFindings"]
        self.assertNotIn("consistencyFindings", artifact["partialIr"])
        self.assertTrue(baseline)
        self.assertEqual(
            {"SAMPLE_PLACEHOLDER_UNVERIFIABLE"},
            {item["code"] for item in baseline},
        )
        self.assertTrue(all(item["status"] == "无法验证" for item in baseline))

        mutated = copy.deepcopy(evidence)
        mutated.samples[0]["data"]["ZXBH"] = "1234567890123456"
        # The real document declares 99 as a valid "other" certificate type;
        # 98 is the controlled value that is genuinely absent from table 5.1.
        mutated.samples[1]["data"]["DATA"]["ZJLX"] = "98"
        mutated.samples[0]["data"]["JYJG"] = "00"
        findings = validate_protocol_evidence(artifact["partialIr"], mutated)
        conflicts = [
            item
            for item in findings
            if item["code"] != "SAMPLE_PLACEHOLDER_UNVERIFIABLE"
        ]

        self.assertEqual(
            {
                "FIELD_LENGTH_EXCEEDED",
                "CODE_VALUE_NOT_DECLARED",
                "FIELD_DIRECTION_MISMATCH",
            },
            {item["code"] for item in conflicts},
        )
        self.assertEqual(3, len(conflicts))
        by_code = {item["code"]: item for item in conflicts}
        for item in conflicts:
            self.assertEqual("ZJSZ001", item["transactionCode"])
            self.assertEqual("request", item["direction"])
            self.assertEqual("ERROR", item["severity"])
            self.assertEqual("待处理", item["status"])
            self.assertIn("samples[", item["sourceLocation"])
        self.assertEqual("$.ZXBH", by_code["FIELD_LENGTH_EXCEEDED"]["jsonPath"])
        self.assertEqual(
            "$.DATA.ZJLX", by_code["CODE_VALUE_NOT_DECLARED"]["jsonPath"]
        )
        self.assertEqual(
            "$.JYJG", by_code["FIELD_DIRECTION_MISMATCH"]["jsonPath"]
        )
        self.assertEqual(
            16, by_code["FIELD_LENGTH_EXCEEDED"]["actualValue"]["length"]
        )
        self.assertEqual("98", by_code["CODE_VALUE_NOT_DECLARED"]["actualValue"])

    def test_protocol_evidence_detects_conflicting_field_declarations(self) -> None:
        artifact = extract_document_to_ir(
            REAL_DOCX,
            llm_callable=lambda _messages: (_ for _ in ()).throw(
                AssertionError("不应调用 LLM")
            ),
        )
        partial_ir = copy.deepcopy(artifact["partialIr"])
        duplicate = copy.deepcopy(partial_ir["fieldTables"][0]["requestFields"][0])
        duplicate["type"] = {"documentType": "Integer", "targetType": "INTEGER"}
        duplicate["required"] = not duplicate["required"]
        partial_ir["fieldTables"][0]["requestFields"].append(duplicate)

        findings = validate_protocol_evidence(
            partial_ir, load_document_evidence(REAL_DOCX)
        )
        conflicts = [
            item for item in findings if item["code"] == "FIELD_DECLARATION_CONFLICT"
        ]

        self.assertEqual(1, len(conflicts))
        self.assertEqual("ZJSZ001", conflicts[0]["transactionCode"])
        self.assertEqual("multiple", conflicts[0]["direction"])
        self.assertIn("requestFields", conflicts[0]["jsonPath"])

    def test_semantic_conflict_requires_two_exact_traceable_quotes(self) -> None:
        evidence = load_document_evidence(REAL_DOCX)
        evidence = replace(
            evidence,
            fragments=[
                {
                    "fragmentId": "P0012",
                    "kind": "paragraph",
                    "ordinal": 12,
                    "sourceLocation": "DOCX 段落 12",
                    "text": "本接口的业务报文使用固定密钥进行加密。",
                },
                {
                    "fragmentId": "P0047",
                    "kind": "paragraph",
                    "ordinal": 47,
                    "sourceLocation": "DOCX 段落 47",
                    "text": "每次请求都重新生成临时密钥，不得复用。",
                },
            ],
        )
        response = {
            "contradictions": [
                {
                    "left": {
                        "fragmentId": "P0012",
                        "quote": "业务报文使用固定密钥进行加密",
                    },
                    "right": {
                        "fragmentId": "P0047",
                        "quote": "每次请求都重新生成临时密钥",
                    },
                    "explanation": "同一报文的密钥同时被声明为固定和逐笔重新生成。",
                }
            ]
        }

        findings, audit = detect_natural_language_conflicts(
            load_json(EXAMPLE_IR), evidence, lambda _messages: response
        )

        self.assertEqual("completed", audit["status"])
        self.assertEqual(1, len(findings))
        finding = findings[0]
        self.assertEqual(
            "NATURAL_LANGUAGE_CONTRADICTION_CANDIDATE", finding["code"]
        )
        self.assertEqual("WARNING", finding["severity"])
        self.assertEqual("候选冲突", finding["status"])
        self.assertEqual(2, len(finding["sourceLocation"]))
        self.assertIn("DOCX 段落 12 字符", finding["sourceLocation"][0])
        self.assertIn("DOCX 段落 47 字符", finding["sourceLocation"][1])

    def test_semantic_conflict_failure_is_non_blocking(self) -> None:
        artifact = extract_document_to_ir(
            REAL_DOCX,
            llm_callable=lambda _messages: (_ for _ in ()).throw(
                RuntimeError("模型不可用")
            ),
            scan_semantic_consistency=True,
        )

        self.assertEqual("unavailable", artifact["semanticConsistencyAudit"]["status"])
        self.assertEqual(
            {"SAMPLE_PLACEHOLDER_UNVERIFIABLE"},
            {item["code"] for item in artifact["consistencyFindings"]},
        )
        self.assertEqual(
            {"transactions", "cryptography", "communications", "crossGroupValidation"},
            {item["taskId"] for item in artifact["pendingConfirmations"]},
        )

    def test_structured_docx_preserves_core_evidence_without_llm_guessing(self) -> None:
        def fail_if_called(_messages: list[dict[str, str]]) -> Any:
            raise AssertionError("结构化 DOCX 不应让 LLM 重猜已识别表格")

        artifact = extract_document_to_ir(REAL_DOCX, llm_callable=fail_if_called)
        partial_ir = artifact["partialIr"]

        self.assertFalse(artifact["complete"])
        self.assertEqual(
            ["ZJSZ001", "ZJSZ002", "ZJSZ003", "ZJSZ004"],
            [item["transactionCode"] for item in partial_ir["transactions"]],
        )
        self.assertEqual(4, len(partial_ir["fieldTables"]))
        self.assertEqual(
            100,
            sum(len(item["requestFields"]) for item in partial_ir["fieldTables"]),
        )
        self.assertEqual(
            26,
            sum(len(item["responseFields"]) for item in partial_ir["fieldTables"]),
        )
        self.assertEqual(4, len(partial_ir["codeTables"]))
        self.assertEqual(
            147,
            sum(len(item["values"]) for item in partial_ir["codeTables"]),
        )
        self.assertEqual(4, len(partial_ir["cryptography"]["policies"]))
        self.assertEqual(4, len(partial_ir["communications"]))
        self.assertEqual(
            {
                "transactions",
                "cryptography",
                "communications",
                "crossGroupValidation",
            },
            {item["taskId"] for item in artifact["pendingConfirmations"]},
        )
        self.assertTrue(
            all(item["attempts"] == 0 for item in artifact["pendingConfirmations"])
        )
        self.assertEqual([], validate_group("fieldTables", partial_ir["fieldTables"]))
        self.assertEqual([], validate_group("codeTables", partial_ir["codeTables"]))

    def test_structured_docx_normalizes_field_facts_deterministically(self) -> None:
        artifact = extract_document_to_ir(
            REAL_DOCX,
            llm_callable=lambda _messages: (_ for _ in ()).throw(
                AssertionError("不应调用 LLM")
            ),
        )
        table = artifact["partialIr"]["fieldTables"][0]
        request_by_name = {item["name"]: item for item in table["requestFields"]}
        response_by_name = {item["name"]: item for item in table["responseFields"]}

        self.assertEqual(
            {"documentType": "Char(15)", "targetType": "STRING", "length": 15},
            request_by_name["ZXBH"]["type"],
        )
        self.assertTrue(request_by_name["ZXBH"]["required"])
        self.assertEqual(
            {"documentType": "String", "targetType": "STRING"},
            request_by_name["DATA"]["type"],
        )
        self.assertEqual(
            "STRING", response_by_name["DATA"]["type"]["targetType"]
        )
        self.assertEqual("DIMENSION_5_1", request_by_name["ZJLX"]["codeDimension"])
        self.assertEqual("yyyyMMdd", request_by_name["FSRQ"]["formatHint"])
        self.assertEqual("DECIMAL", response_by_name["KCHJE"]["type"]["targetType"])
        session_key = artifact["partialIr"]["cryptography"]["policies"][0][
            "sessionKey"
        ]
        self.assertEqual({"perMessage": True}, session_key)

    def test_target_type_mapping_handles_heterogeneous_type_descriptions(self) -> None:
        cases = {
            "字符串": "STRING",
            "CHAR(32)": "STRING",
            "AN": "STRING",
            "整数": "INTEGER",
            "LONG": "LONG",
            "金额": "DECIMAL",
            "NUMERIC(12,2)": "DECIMAL",
            "日期型": "DATE",
            "DATETIME": "DATETIME",
            "是否": "BOOLEAN",
            "Y/N": "BOOLEAN",
            "BYTES": "BINARY",
            "数组": "ARRAY",
            "JSON": "OBJECT",
            "CustomStruct": "STRING",
            "": "STRING",
        }
        for source_type, expected in cases.items():
            with self.subTest(source_type=source_type):
                self.assertEqual(expected, infer_target_type(source_type))

    def test_structured_docx_defaults_unknown_type_to_string(self) -> None:
        evidence = copy.deepcopy(load_document_evidence(REAL_DOCX))
        evidence.field_tables[0]["rows"][0]["数据类型"] = "CustomStruct"

        with patch(
            "ir_pipeline.extractor.load_document_evidence", return_value=evidence
        ):
            artifact = extract_document_to_ir(
                REAL_DOCX,
                llm_callable=lambda _messages: (_ for _ in ()).throw(
                    AssertionError("结构化 DOCX 不应调用 LLM")
                ),
            )

        first_field = artifact["partialIr"]["fieldTables"][0]["requestFields"][0]
        self.assertEqual(
            {"documentType": "CustomStruct", "targetType": "STRING"},
            first_field["type"],
        )
        self.assertNotIn(
            "fieldTables:ZJSZ001",
            {item["taskId"] for item in artifact["pendingConfirmations"]},
        )

    def test_five_narrow_tasks_extract_valid_first_groups(self) -> None:
        fake = RoutedFakeLLM()

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertTrue(artifact["complete"])
        self.assertEqual([], artifact["pendingConfirmations"])
        self.assertEqual([], validate_predecision_ir(artifact["partialIr"]))
        self.assertEqual(
            {
                "transactions",
                "fieldTables:TX_A",
                "codeTables",
                "cryptography",
                "communications",
                "fieldSemantics",
            },
            set(fake.counts),
        )
        self.assertEqual(6, len(fake.messages))
        for messages in fake.messages:
            system = messages[0]["content"]
            self.assertNotIn("generationDecisions", system)
            self.assertIn("只能复制或结构化文档中明确出现的事实", system)

    def test_complete_decision_is_rule_only_and_passes_official_validator(self) -> None:
        extraction = extract_document_to_ir(DOCUMENT, llm_callable=RoutedFakeLLM())

        result = decide_complete_ir(extraction)

        self.assertEqual([], validate_complete_ir(result.ir))
        self.assertEqual(0, result.report["llmChoiceCount"])
        decisions = result.ir["generationDecisions"]
        self.assertEqual("EMPTY_TODO_ONLY", decisions["businessStubs"][0]["bodyPolicy"])
        self.assertEqual("NONE", decisions["persistencePlans"][0]["mode"])
        self.assertEqual(1, len(decisions["adaptationSeams"]))
        self.assertEqual(
            [
                {"sourceCode": "A", "targetCode": "01"},
                {"sourceCode": "B", "targetCode": "02"},
            ],
            decisions["adaptationSeams"][0]["mappings"],
        )
        serialized = json.dumps(result.ir, ensure_ascii=False)
        self.assertNotIn("keyValue", serialized)
        self.assertNotIn("privateKey", serialized)

    def test_deferred_crypto_values_become_region_profile_items(self) -> None:
        partial_ir = load_json(EXAMPLE_IR)
        policy = partial_ir["cryptography"]["policies"][0]
        references = {
            "cryptoMode": (
                "ENUM",
                {
                    "referenceType": "DEPLOYMENT_PLACEHOLDER",
                    "referenceName": "TBD_TX_A_CRYPTO_MODE",
                },
            ),
            "ciphertextEncoding": (
                "ENUM",
                {
                    "referenceType": "DEPLOYMENT_PLACEHOLDER",
                    "referenceName": "TBD_TX_A_CIPHERTEXT_ENCODING",
                },
            ),
            "sessionKeyLengthBytes": (
                "INTEGER",
                {
                    "referenceType": "DEPLOYMENT_PLACEHOLDER",
                    "referenceName": "TBD_TX_A_SESSION_KEY_LENGTH_BYTES",
                },
            ),
        }
        policy["algorithms"]["mode"] = references["cryptoMode"][1]
        policy["ciphertextEncoding"] = references["ciphertextEncoding"][1]
        policy["sessionKey"]["lengthBytes"] = references[
            "sessionKeyLengthBytes"
        ][1]

        result = decide_complete_ir({"partialIr": partial_ir, "complete": True})

        self.assertEqual([], validate_complete_ir(result.ir))
        profiles = {
            item["reference"]["referenceName"]: item
            for item in result.ir["generationDecisions"]["regionProfileItems"]
        }
        for item_name, (value_type, reference) in references.items():
            with self.subTest(item_name=item_name):
                profile = profiles[reference["referenceName"]]
                self.assertEqual(value_type, profile["valueType"])
                self.assertEqual(["TX_A"], profile["appliesToTransactions"])

    def test_hallucinated_transaction_retries_then_succeeds(self) -> None:
        fake = RoutedFakeLLM(
            {
                "transactions": [
                    {
                        "transactions": [
                            {
                                "transactionCode": "FAKE_TX",
                                "transactionName": "文档不存在的交易",
                                "entryType": "HTTP",
                            }
                        ]
                    }
                ]
            }
        )

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertTrue(artifact["complete"])
        transaction_traces = [
            item for item in artifact["taskTraces"] if item["taskId"] == "transactions"
        ]
        self.assertEqual(2, len(transaction_traces))
        self.assertFalse(transaction_traces[0]["passed"])
        self.assertTrue(transaction_traces[1]["passed"])
        self.assertIn("previousValidationErrors", fake.messages[1][1]["content"])

    def test_required_flag_must_match_its_document_field_row(self) -> None:
        invalid = copy.deepcopy(extraction_responses()["fieldTables:TX_A"])
        invalid["fieldTable"]["requestFields"][0]["required"] = False
        fake = RoutedFakeLLM({"fieldTables:TX_A": [invalid]})

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertTrue(artifact["complete"])
        traces = [
            item
            for item in artifact["taskTraces"]
            if item["taskId"] == "fieldTables:TX_A"
        ]
        self.assertEqual(2, len(traces))
        self.assertIn("required 与文档字段行不一致", ";".join(traces[0]["errors"]))

    def test_wrong_transaction_field_table_retries_inside_runner(self) -> None:
        wrong = copy.deepcopy(extraction_responses()["fieldTables:TX_A"])
        wrong["fieldTable"]["transactionCode"] = "TX_B"
        fake = RoutedFakeLLM({"fieldTables:TX_A": [wrong]})

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        traces = [
            item
            for item in artifact["taskTraces"]
            if item["taskId"] == "fieldTables:TX_A"
        ]
        self.assertEqual(2, len(traces))
        self.assertFalse(traces[0]["passed"])
        self.assertIn("其他交易的字段表", ";".join(traces[0]["errors"]))
        self.assertTrue(traces[1]["passed"])
        self.assertNotIn(
            "fieldTables:TX_A",
            {item["taskId"] for item in artifact["pendingConfirmations"]},
        )

    def test_three_failures_become_pending_without_fabricated_group(self) -> None:
        fake = RoutedFakeLLM(
            {"codeTables": ["not json", "still not json", {"wrong": []}]}
        )

        artifact = extract_document_to_ir(
            DOCUMENT, llm_callable=fake, max_attempts=3
        )

        self.assertFalse(artifact["complete"])
        self.assertEqual([], artifact["partialIr"]["codeTables"])
        pending = [
            item for item in artifact["pendingConfirmations"]
            if item["taskId"] == "codeTables"
        ]
        self.assertEqual(1, len(pending))
        self.assertEqual("待人工确认", pending[0]["status"])
        self.assertEqual(3, pending[0]["attempts"])
        with self.assertRaisesRegex(ValueError, "待人工确认"):
            decide_complete_ir(artifact)

    def test_explicit_skipped_answer_does_not_retry_or_fabricate(self) -> None:
        fake = RoutedFakeLLM(
            {
                "codeTables": [
                    {"skipped": True, "reason": "文档只给了码值说明，没有码值表"}
                ]
            }
        )

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertEqual([], artifact["partialIr"]["codeTables"])
        traces = [
            item
            for item in artifact["taskTraces"]
            if item["taskId"] == "codeTables"
        ]
        self.assertEqual(1, len(traces))
        self.assertFalse(traces[0]["passed"])
        self.assertTrue(traces[0]["skipped"])
        pending = [
            item
            for item in artifact["pendingConfirmations"]
            if item["taskId"] == "codeTables"
        ]
        self.assertEqual(1, len(pending))
        self.assertIn("已跳过", pending[0]["reason"])

    def test_resume_reuses_valid_groups_without_new_llm_calls(self) -> None:
        first_fake = RoutedFakeLLM()
        first = extract_document_to_ir(DOCUMENT, llm_callable=first_fake)

        def fail_if_called(_messages: list[dict[str, str]]) -> Any:
            raise AssertionError("validated groups must not call the LLM again")

        resumed = extract_document_to_ir(
            DOCUMENT,
            llm_callable=fail_if_called,
            resume_artifact=first,
        )

        self.assertTrue(resumed["complete"])
        self.assertEqual(10, len(resumed["taskTraces"]))
        reused = resumed["taskTraces"][-5:]
        self.assertTrue(all(item["reused"] for item in reused))
        self.assertTrue(all(item["errors"] == [] for item in reused))

    def test_secret_in_model_output_is_rejected_and_not_persisted(self) -> None:
        secret = "0123456789abcdef0123456789abcdef"
        invalid = copy.deepcopy(extraction_responses()["cryptography"])
        invalid["cryptography"]["policies"][0]["keyValue"] = secret
        fake = RoutedFakeLLM({"cryptography": [invalid]})

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertTrue(artifact["complete"])
        crypto_traces = [
            item for item in artifact["taskTraces"] if item["taskId"] == "cryptography"
        ]
        self.assertEqual(2, len(crypto_traces))
        self.assertIn("疑似包含密钥", ";".join(crypto_traces[0]["errors"]))
        self.assertNotIn(secret, json.dumps(artifact, ensure_ascii=False))

    def test_document_secret_is_redacted_before_any_prompt(self) -> None:
        secret = "fedcba9876543210fedcba9876543210"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "secret.txt"
            path.write_text(f"密钥值: {secret}\n交易 TX_A", encoding="utf-8")
            evidence = load_document_evidence(path)

        self.assertNotIn(secret, evidence.text)
        self.assertIn(REDACTED, evidence.text)
        self.assertGreater(evidence.redaction_count, 0)

    def test_limited_choice_rejects_free_text_and_out_of_enum(self) -> None:
        responses = iter(
            [
                "我认为应该用 HTTP",
                {"choice": "FTP"},
                {"choice": "HTTP"},
            ]
        )
        captured: list[list[dict[str, str]]] = []

        def fake(messages: list[dict[str, str]]) -> Any:
            captured.append(messages)
            return next(responses)

        result = choose_from_enum(
            "entry_type",
            "入口类型是什么？",
            ["HTTP", "SOCKET"],
            "文档提到 HTTP 或 socket，但上下文待确认",
            llm_callable=fake,
        )

        self.assertEqual("HTTP", result.choice)
        self.assertEqual(3, len(result.attempts))
        self.assertIsNone(result.pending_confirmation)
        self.assertTrue(all("options" in messages[1]["content"] for messages in captured))

    def test_limited_choice_exhaustion_requires_manual_confirmation(self) -> None:
        result = choose_from_enum(
            "crypto_scheme",
            "选择固定加密方案",
            ["NONE", "ENVELOPE_SM2_SM4", "STATIC_SM4_ECB"],
            "文档线索不足",
            llm_callable=lambda _messages: {"choice": "CUSTOM_SCHEME"},
            max_attempts=2,
        )

        self.assertIsNone(result.choice)
        self.assertEqual(2, len(result.attempts))
        self.assertEqual("待人工确认", result.pending_confirmation["status"])
        self.assertEqual(
            ["NONE", "ENVELOPE_SM2_SM4", "STATIC_SM4_ECB"],
            result.pending_confirmation["allowedOptions"],
        )


class MessageEnvelopeExtractionTests(unittest.TestCase):
    """公共报文头表应该沉淀成可选 messageEnvelopes 分组，而不是被丢弃。"""

    def _write_enveloped_docx(self, directory: Path) -> Path:
        document = Document()
        document.add_heading("报文接口规范", level=1)
        document.add_paragraph("报文采用 XML 格式封装，结构为 <message><head/><body/></message>。")
        document.add_heading("报文头", level=3)
        document.add_heading("报文格式(结算应用系统输出，中心输入)", level=4)
        request_head = document.add_table(rows=2, cols=5)
        for cell, value in zip(
            request_head.rows[0].cells, ("节点", "字段名称", "中文描述", "数据类型", "是否必须")
        ):
            cell.text = value
        for cell, value in zip(
            request_head.rows[1].cells, ("HEAD", "TxCode", "交易码", "Char(7)", "M")
        ):
            cell.text = value
        document.add_heading("报文格式(中心输出，结算应用系统输入)", level=4)
        response_head = document.add_table(rows=2, cols=5)
        for cell, value in zip(
            response_head.rows[0].cells, ("节点", "字段名称", "中文描述", "数据类型", "是否必须")
        ):
            cell.text = value
        for cell, value in zip(
            response_head.rows[1].cells, ("HEAD", "RtnCode", "返回码", "Char(20)", "M")
        ):
            cell.text = value
        document.add_heading("报文体", level=3)
        document.add_heading("商贷查询(BDC163)", level=4)
        document.add_heading("报文格式(结算应用系统输出，中心输入)", level=5)
        request_body = document.add_table(rows=2, cols=5)
        for cell, value in zip(
            request_body.rows[0].cells, ("节点", "字段名称", "中文描述", "数据类型", "是否必须")
        ):
            cell.text = value
        for cell, value in zip(
            request_body.rows[1].cells, ("BODY", "EmpName", "职工姓名", "Char(30)", "M")
        ):
            cell.text = value
        document.add_heading("报文格式(中心输出，结算应用系统输入)", level=5)
        response_body = document.add_table(rows=2, cols=5)
        for cell, value in zip(
            response_body.rows[0].cells, ("节点", "字段名称", "中文描述", "数据类型", "是否必须")
        ):
            cell.text = value
        for cell, value in zip(
            response_body.rows[1].cells, ("BODY", "AppPrStatus", "处理状态", "Char(1)", "M")
        ):
            cell.text = value
        path = directory / "enveloped.docx"
        document.save(path)
        return path

    def test_head_tables_become_message_envelope(self) -> None:
        from ir_pipeline.extractor import (
            _structured_message_envelopes,
            _structured_field_tables,
        )

        with tempfile.TemporaryDirectory() as directory:
            evidence = load_document_evidence(
                self._write_enveloped_docx(Path(directory))
            )

        envelopes = _structured_message_envelopes(evidence, ["BDC163"], {})

        self.assertEqual(1, len(envelopes))
        envelope = envelopes[0]
        self.assertEqual("XML", envelope["messageFormat"])
        self.assertEqual(["BDC163"], envelope["appliesToTransactionCodes"])
        self.assertEqual(
            {
                "rootElement": "message",
                "headElement": "head",
                "bodyElement": "body",
                "fieldElement": "field",
                "listElement": "field-list",
                "nameAttribute": "name",
            },
            envelope["wrapper"],
        )
        self.assertEqual(
            ["TxCode"], [field["name"] for field in envelope["requestHeadFields"]]
        )
        self.assertEqual(
            ["RtnCode"], [field["name"] for field in envelope["responseHeadFields"]]
        )
        self.assertEqual([], validate_group("messageEnvelopes", envelopes))

        # 报文头字段不进入交易报文体字段表。
        body_tables = _structured_field_tables(evidence, ["BDC163"], {})
        self.assertEqual(1, len(body_tables))
        self.assertEqual(
            ["EmpName"], [field["name"] for field in body_tables[0]["requestFields"]]
        )
        self.assertEqual(
            ["AppPrStatus"],
            [field["name"] for field in body_tables[0]["responseFields"]],
        )

    def test_flat_document_has_no_message_envelope(self) -> None:
        from ir_pipeline.extractor import _structured_message_envelopes

        evidence = load_document_evidence(DOCUMENT)
        self.assertEqual([], _structured_message_envelopes(evidence, ["TX_A"], {}))

    def test_envelope_group_is_optional_in_predecision_validation(self) -> None:
        ir = load_json(EXAMPLE_IR)
        partial_ir = {
            key: ir[key]
            for key in (
                "irVersion",
                "transactions",
                "fieldTables",
                "codeTables",
                "cryptography",
                "communications",
            )
        }

        self.assertEqual([], validate_predecision_ir(partial_ir))

        partial_ir["messageEnvelopes"] = [
            {
                "envelopeId": "TEST_ENVELOPE",
                "messageFormat": "XML",
                "appliesToTransactionCodes": [
                    ir["transactions"][0]["transactionCode"]
                ],
                "wrapper": {
                    "rootElement": "message",
                    "headElement": "head",
                    "bodyElement": "body",
                    "fieldElement": "field",
                    "listElement": "field-list",
                    "nameAttribute": "name",
                },
                "requestHeadFields": ir["fieldTables"][0]["requestFields"][:1],
                "responseHeadFields": ir["fieldTables"][0]["responseFields"][:1],
            }
        ]
        self.assertEqual([], validate_predecision_ir(partial_ir))


class SectionScopedEvidenceTests(unittest.TestCase):
    """没有交易码/方向列的字段表也应能按所在章节取证。"""

    def _write_sectioned_docx(self, directory: Path) -> Path:
        document = Document()
        document.add_paragraph("六、专户管理系统消息定义")
        document.add_paragraph("·6.1.1 PRICP 通知 BANK 获取工资专户开户申请（2132）")
        document.add_paragraph("·6.1.1.1 请求数据包")
        table = document.add_table(rows=2, cols=5)
        for cell, value in zip(
            table.rows[0].cells, ("参数名称", "类型", "长度", "必填", "说明")
        ):
            cell.text = value
        for cell, value in zip(table.rows[1].cells, ("ReqCode", "string", "50", "是", "申请单编号")):
            cell.text = value
        path = directory / "section-protocol.docx"
        document.save(path)
        return path

    def test_non_directional_section_has_no_phantom_code(self):
        self.assertIsNone(
            _section_transaction_code("·5.2 消息类型（Message Type）")
        )
        self.assertIsNone(_section_transaction_code("·5.6.2 一般性请求数据"))
        self.assertEqual(
            "SECTION_6_1", _section_transaction_code("·6.1.1 请求数据包")
        )

    def test_field_table_without_code_column_is_grounded_by_section(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_sectioned_docx(Path(directory))
            evidence = load_document_evidence(path)

        field_table = evidence.field_tables[0]
        self.assertEqual("2132", field_table["transactionCode"])
        self.assertEqual("request", field_table["direction"])

        errors = _ground_field_table(
            {
                "transactionCode": "2132",
                "requestFields": [
                    {
                        "name": "ReqCode",
                        "description": "申请单编号",
                        "type": {"documentType": "string"},
                        "required": True,
                    }
                ],
                "responseFields": [],
            },
            evidence,
        )
        self.assertEqual([], errors)


class BinaryFrameEvidenceTests(unittest.TestCase):
    """带字节数的消息头/体/尾表应产出定长帧绑定，而不是字段表。"""

    def _write_frame_docx(self, directory: Path) -> Path:
        document = Document()
        document.add_paragraph("五、通讯协议")
        document.add_paragraph("·5.2 消息类型（Message Type）")
        self._add_frame_table(
            document,
            [("Message Type", "4", "ascii string", "消息类型")],
        )
        document.add_paragraph("·5.3 消息头（Message Header）")
        self._add_frame_table(
            document,
            [
                ("MsgID", "8", "ascii string", "消息流水号 注：左补空格"),
                ("Cmd", "4", "ascii string", "命令或响应类型 注：左补空格"),
            ],
        )
        document.add_paragraph("·5.4 消息体（Message Body）")
        self._add_frame_table(
            document,
            [
                ("PacketSize", "8", "ascii string", "数据包的长度 注：左补空格"),
                ("Packet", "无限制", "ascii string", "数据包"),
            ],
        )
        document.add_paragraph("·5.5 消息尾（Message Foot）")
        self._add_frame_table(
            document,
            [("EndSign", "1", "ascii string", "消息结束标记，置空“0”")],
        )
        document.add_paragraph(
            "采用短连接，T=60 秒超时。所有消息都使用 PKT_FULL（1001）消息类型。"
        )
        path = directory / "binary-frame-protocol.docx"
        document.save(path)
        return path

    def _add_frame_table(self, document, rows) -> None:
        table = document.add_table(rows=len(rows) + 1, cols=4)
        for cell, value in zip(
            table.rows[0].cells, ("字段名称", "字节数", "数据类型", "中文描述")
        ):
            cell.text = value
        for row, values in zip(table.rows[1:], rows):
            for cell, value in zip(row.cells, values):
                cell.text = value

    def test_frame_tables_are_not_message_envelope_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_frame_docx(Path(directory))
            parsed = parse_docx(path)
            evidence = load_document_evidence(path)

        self.assertEqual(
            ["TYPE", "HEAD", "BODY", "TAIL"],
            [table.frame_section for table in parsed.tables],
        )
        self.assertTrue(all(table.section is None for table in parsed.tables))
        self.assertFalse(
            any(table["messageSection"] for table in evidence.field_tables)
        )

    def test_binary_frame_binding_uses_ordered_segments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_frame_docx(Path(directory))
            evidence = load_document_evidence(path)

        binding = _structured_socket_binding(evidence)

        self.assertIsNotNone(binding)
        self.assertEqual("BINARY_FRAME", binding["framing"])
        self.assertEqual("Cmd", binding["transactionCodeField"])
        self.assertEqual("PacketSize", binding["payloadLengthField"])
        self.assertEqual(24, binding["headerBytes"])
        self.assertEqual(1, binding["trailerBytes"])
        self.assertEqual("SHORT", binding["connectionMode"])
        self.assertEqual(60, binding["timeoutSeconds"])
        roles = [field["role"] for field in binding["frameFields"]]
        self.assertEqual(
            [
                "MESSAGE_TYPE",
                "SEQUENCE",
                "TRANSACTION_CODE",
                "PAYLOAD_LENGTH",
                "PAYLOAD",
                "TRAILER",
            ],
            roles,
        )
        self.assertEqual("1001", binding["frameFields"][0]["constant"])
        self.assertEqual("0", binding["frameFields"][-1]["constant"])


class SectionReferenceResolutionTests(unittest.TestCase):
    """公共数据包被引用时应内联到引用方，而不是伪装成交易。"""

    def _write_reference_docx(self, directory: Path) -> Path:
        document = Document()
        document.add_paragraph("·5.6.2 一般性请求数据（ReqCodeInfo）")
        table = document.add_table(rows=3, cols=3)
        for cell, value in zip(
            table.rows[0].cells, ("字段名称", "数据类型", "备注")
        ):
            cell.text = value
        for row, values in zip(
            table.rows[1:],
            (("ReqCode", "string", "申请单编码"), ("Mode", "int", "交换方式")),
        ):
            for cell, value in zip(row.cells, values):
                cell.text = value
        document.add_paragraph("·5.6.3 一般性应答数据（ResultInfo）")
        table = document.add_table(rows=2, cols=3)
        for cell, value in zip(
            table.rows[0].cells, ("字段名称", "数据类型", "备注")
        ):
            cell.text = value
        for cell, value in zip(
            table.rows[1].cells, ("Msg", "string", "调用结果描述")
        ):
            cell.text = value
        document.add_paragraph("·6.1.1 查询工资专户（1001）")
        document.add_paragraph("·6.1.1.1 请求数据包")
        document.add_paragraph("专户查询信息 ReqCodeInfo：")
        document.add_paragraph("·6.1.1.2 应答数据包")
        document.add_paragraph("参见 5.6.3")
        path = directory / "reference-protocol.docx"
        document.save(path)
        return path

    def test_referenced_shared_blocks_are_not_transactions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_reference_docx(Path(directory))
            evidence = load_document_evidence(path)

        dimensions: dict[str, str] = {}
        definitions = _shared_payload_definitions(evidence, dimensions)
        references, named_blocks = _section_references(
            evidence, definitions, dimensions
        )

        self.assertEqual(
            {"ReqCodeInfo", "ResultInfo"}, set(definitions)
        )
        self.assertEqual(
            "5.6.2", definitions["ReqCodeInfo"]["section"]
        )
        self.assertEqual(
            [
                ("1001", "request", "ReqCodeInfo"),
                ("1001", "response", "ResultInfo"),
            ],
            references,
        )
        self.assertEqual({"ReqCodeInfo", "ResultInfo"}, _shared_definition_codes(
            definitions, references
        ))

    def test_generic_definition_siblings_are_shared_without_references(self) -> None:
        document = Document()
        document.add_paragraph("·5.6 一般性约定")
        document.add_paragraph("·5.6.2 一般性请求数据（ReqCodeInfo）")
        table = document.add_table(rows=2, cols=3)
        for cell, value in zip(
            table.rows[0].cells, ("字段名称", "数据类型", "备注")
        ):
            cell.text = value
        for cell, value in zip(
            table.rows[1].cells, ("ReqCode", "string", "申请单编码")
        ):
            cell.text = value
        document.add_paragraph("·5.6.4 对账请求数据（ReqCheck）")
        table = document.add_table(rows=2, cols=3)
        for cell, value in zip(
            table.rows[0].cells, ("字段名称", "数据类型", "备注")
        ):
            cell.text = value
        for cell, value in zip(
            table.rows[1].cells, ("ReqDate", "string", "对账日期")
        ):
            cell.text = value

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "generic-definitions.docx"
            document.save(path)
            evidence = load_document_evidence(path)

        definitions = _shared_payload_definitions(evidence, {})
        self.assertEqual({"ReqCodeInfo", "ReqCheck"}, set(definitions))
        self.assertEqual(
            {"ReqCodeInfo", "ReqCheck"}, _shared_definition_codes(definitions, [])
        )


class TransactionArbitrationTests(unittest.TestCase):
    def test_arbitration_is_off_by_default(self) -> None:
        fake = RoutedFakeLLM()

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertFalse(artifact["transactionArbitration"]["enabled"])
        self.assertEqual("disabled", artifact["transactionArbitration"]["status"])
        self.assertEqual(
            ["TX_A"],
            [
                item["transactionCode"]
                for item in artifact["partialIr"]["transactions"]
            ],
        )
        self.assertNotIn(
            "transactions:arbitration",
            [trace["taskId"] for trace in artifact["taskTraces"]],
        )

    def test_model_can_veto_phantom_transaction(self) -> None:
        evidence = load_document_evidence(DOCUMENT)
        transactions = [
            {"transactionCode": "TX_A", "transactionName": "示例信息查询"},
            {"transactionCode": "PHANTOM", "transactionName": "公共数据包"},
        ]
        decisions = {
            "decisions": [
                {
                    "transactionCode": "PHANTOM",
                    "keep": False,
                    "kind": "SHARED_PAYLOAD",
                    "reason": "5.2 公共数据包",
                }
            ]
        }

        kept, audit = _arbitrate_transactions(
            transactions, evidence, lambda _messages: decisions
        )

        self.assertEqual(["TX_A"], [item["transactionCode"] for item in kept])
        self.assertEqual("ok", audit["status"])
        self.assertEqual(["PHANTOM"], audit["droppedCodes"])

    def test_arbitration_failure_keeps_rule_result(self) -> None:
        evidence = load_document_evidence(DOCUMENT)
        transactions = [
            {"transactionCode": "TX_A", "transactionName": "示例信息查询"},
            {"transactionCode": "PHANTOM", "transactionName": "公共数据包"},
        ]

        def failing(_messages):
            raise RuntimeError("裁决服务不可用")

        kept, audit = _arbitrate_transactions(transactions, evidence, failing)

        self.assertEqual(
            ["TX_A", "PHANTOM"],
            [item["transactionCode"] for item in kept],
        )
        self.assertEqual("error", audit["status"])

    def test_arbitration_records_trace_when_enabled(self) -> None:
        class ArbitratingFake(RoutedFakeLLM):
            def __call__(self, messages):
                if "[IR_NARROW_TASK:" not in messages[0]["content"]:
                    return {
                        "decisions": [
                            {
                                "transactionCode": "TX_A",
                                "keep": False,
                                "kind": "NOT_TRANSACTION",
                                "reason": "示例章节",
                            }
                        ]
                    }
                return super().__call__(messages)

        artifact = extract_document_to_ir(
            DOCUMENT,
            llm_callable=ArbitratingFake(),
            arbitrate_transactions=True,
        )

        self.assertTrue(artifact["transactionArbitration"]["enabled"])
        self.assertEqual("ok", artifact["transactionArbitration"]["status"])
        self.assertEqual(
            ["TX_A"], artifact["transactionArbitration"]["droppedCodes"]
        )
        self.assertEqual([], artifact["partialIr"]["transactions"])
        self.assertIn(
            "transactions:arbitration",
            [trace["taskId"] for trace in artifact["taskTraces"]],
        )


class SharedPayloadMergeTests(unittest.TestCase):
    def test_existing_field_absorbs_missing_metadata(self) -> None:
        field_tables = {
            "TX": {
                "transactionCode": "TX",
                "requestFields": [
                    {
                        "name": "ReqCode",
                        "description": "请求码",
                        "type": {"documentType": "Char(2)"},
                        "required": True,
                    }
                ],
                "responseFields": [],
            }
        }
        definitions = {
            "ReqCodeInfo": {
                "section": "5.6.2",
                "fields": [
                    {
                        "name": "ReqCode",
                        "description": "请求码",
                        "type": {"documentType": "Char(2)"},
                        "required": True,
                        "note": "0-失败；1-成功",
                        "requiredWhen": "每笔必填",
                    }
                ],
            }
        }

        _apply_reference_fields(
            field_tables,
            [("TX", "request", "ReqCodeInfo")],
            definitions,
            {},
        )

        fields = field_tables["TX"]["requestFields"]
        self.assertEqual(1, len(fields))
        self.assertEqual("0-失败；1-成功", fields[0]["note"])
        self.assertEqual("每笔必填", fields[0]["requiredWhen"])

    def test_duplicate_fields_are_merged_not_repeated(self) -> None:
        field_tables = {
            "TX": {
                "transactionCode": "TX",
                "requestFields": [
                    {
                        "name": "AcctNo",
                        "description": "账号",
                        "type": {"documentType": "Char(32)"},
                        "required": True,
                    },
                    {
                        "name": "AcctNo",
                        "description": "账号",
                        "type": {"documentType": "Char(32)"},
                        "required": True,
                        "note": "账户账号",
                    },
                ],
                "responseFields": [],
            }
        }

        _apply_reference_fields(field_tables, [], {}, {})

        fields = field_tables["TX"]["requestFields"]
        self.assertEqual(1, len(fields))
        self.assertEqual("账户账号", fields[0]["note"])

    def test_nested_shared_children_are_merged_by_name(self) -> None:
        field_tables = {
            "TX": {
                "transactionCode": "TX",
                "requestFields": [
                    {
                        "name": "Detail",
                        "description": "明细",
                        "type": {"documentType": "Object", "targetType": "OBJECT"},
                        "required": True,
                        "subFields": [
                            {
                                "name": "Amount",
                                "description": "金额",
                                "type": {"documentType": "Number"},
                                "required": True,
                            }
                        ],
                    }
                ],
                "responseFields": [],
            }
        }
        definitions = {
            "DetailInfo": {
                "section": "5.6.3",
                "fields": [
                    {
                        "name": "Detail",
                        "description": "明细",
                        "type": {"documentType": "Object"},
                        "required": True,
                        "subFields": [
                            {
                                "name": "Amount",
                                "description": "金额",
                                "type": {"documentType": "Number"},
                                "required": True,
                                "note": "两位小数",
                            },
                            {
                                "name": "Currency",
                                "description": "币种",
                                "type": {"documentType": "Char(3)"},
                                "required": False,
                            },
                        ],
                    }
                ],
            }
        }

        _apply_reference_fields(
            field_tables,
            [("TX", "request", "DetailInfo")],
            definitions,
            {},
        )

        parent = field_tables["TX"]["requestFields"][0]
        children = {child["name"]: child for child in parent["subFields"]}
        self.assertEqual({"Amount", "Currency"}, set(children))
        self.assertEqual("两位小数", children["Amount"]["note"])


class FieldErrorPendingTests(unittest.TestCase):
    def test_field_errors_map_to_exact_confirmation_paths(self) -> None:
        errors = [
            "[0].requestFields[2].name: '' is too short",
            "[0].requestFields[2].type.documentType: 'x' is not one of ['String']",
            "[0].responseFields[0].required: None is not of type 'boolean'",
            "字段 Foo 未在文档中找到证据",
        ]

        pending = _field_error_pendings(errors, "2132")
        reasons = {item.path: item.reason for item in pending}

        self.assertEqual(3, len(pending))
        self.assertIn(
            "is too short", reasons["$.fieldTables[2132].requestFields[2]"]
        )
        self.assertIn(
            "None is not of type 'boolean'",
            reasons["$.fieldTables[2132].responseFields[0]"],
        )
        self.assertIn(
            "字段 Foo 未在文档中找到证据", reasons["$.fieldTables[2132]"]
        )
        for item in pending:
            self.assertEqual("fieldTables:2132", item.task_id)


class ReconciliationTests(unittest.TestCase):
    def _evidence(self, samples: list[dict[str, Any]]) -> Any:
        return replace(load_document_evidence(DOCUMENT), samples=samples)

    def _field(self, name: str, **extra) -> dict[str, Any]:
        field = {
            "name": name,
            "description": name,
            "type": {"documentType": "Char(8)"},
            "required": True,
        }
        field.update(extra)
        return field

    def test_sample_field_missing_from_table_is_reported(self) -> None:
        evidence = self._evidence(
            [
                {
                    "interfaceCode": "TX_A",
                    "direction": "request",
                    "data": {"knownField": "1", "ghostField": "2"},
                }
            ]
        )
        table = {
            "transactionCode": "TX_A",
            "requestFields": [self._field("knownField")],
            "responseFields": [],
        }

        audit = _reconcile_field_tables([table], [], evidence)

        kinds = {(issue["kind"], issue["field"]) for issue in audit["issues"]}
        self.assertIn(("SAMPLE_FIELD_MISSING_IN_TABLE", "ghostField"), kinds)
        self.assertNotIn(("SAMPLE_FIELD_MISSING_IN_TABLE", "knownField"), kinds)
        self.assertEqual(audit["issueCount"], len(audit["issues"]))

    def test_sample_value_checks_enum_and_length(self) -> None:
        evidence = self._evidence(
            [
                {
                    "interfaceCode": "TX_A",
                    "direction": "request",
                    "data": {"Status": "9", "Name": "ABCDEF"},
                }
            ]
        )
        table = {
            "transactionCode": "TX_A",
            "requestFields": [
                self._field(
                    "Status",
                    enumValues=[
                        {"code": "0", "meaning": "否"},
                        {"code": "1", "meaning": "是"},
                    ],
                    type={"documentType": "Char(1)", "length": 1},
                ),
                self._field(
                    "Name", type={"documentType": "Char(4)", "length": 4}
                ),
            ],
            "responseFields": [],
        }

        audit = _reconcile_field_tables([table], [], evidence)

        kinds = {(issue["kind"], issue["field"]) for issue in audit["issues"]}
        self.assertIn(("SAMPLE_VALUE_OUTSIDE_ENUM", "Status"), kinds)
        self.assertIn(("SAMPLE_VALUE_TOO_LONG", "Name"), kinds)

    def test_code_dimension_and_enum_consistency_are_checked(self) -> None:
        table = {
            "transactionCode": "TX_A",
            "requestFields": [
                self._field("PayType", codeDimension="支付类型码"),
                self._field(
                    "TradeType",
                    codeDimension="交易类型码",
                    enumValues=[
                        {"code": "01", "meaning": "转账"},
                        {"code": "03", "meaning": "其他"},
                    ],
                ),
            ],
            "responseFields": [],
        }
        code_tables = [
            {
                "dimensionName": "交易类型码",
                "values": [
                    {"code": "01", "meaning": "转账"},
                    {"code": "02", "meaning": "现金"},
                ],
            }
        ]

        audit = _reconcile_field_tables([table], code_tables, self._evidence([]))

        kinds = {(issue["kind"], issue["field"]) for issue in audit["issues"]}
        self.assertIn(("CODE_DIMENSION_UNRESOLVED", "PayType"), kinds)
        self.assertIn(("ENUM_CODE_TABLE_MISMATCH", "TradeType"), kinds)


class FieldSemanticsTests(unittest.TestCase):
    def _table(self, note: str, **extra) -> dict:
        field = {
            "name": "ApplyDate",
            "description": "申请日期",
            "type": {"documentType": "Char(8)", "targetType": "STRING"},
            "required": True,
            "note": note,
        }
        field.update(extra)
        return {
            "transactionCode": "2132",
            "requestFields": [field],
            "responseFields": [],
        }

    def test_model_fills_missing_semantics_from_note(self) -> None:
        table = self._table("格式为YYYYMMDD；当交易类型为01时必填")

        audit = _enrich_field_semantics(
            [table],
            lambda _messages: {
                "fields": [
                    {
                        "path": "2132.requestFields[0]",
                        "formatHint": "YYYYMMDD",
                        "requiredWhen": "当交易类型为01时必填",
                    }
                ]
            },
        )

        field = table["requestFields"][0]
        self.assertEqual("YYYYMMDD", field["formatHint"])
        self.assertEqual("当交易类型为01时必填", field["requiredWhen"])
        self.assertEqual("ok", audit["status"])
        self.assertEqual(2, audit["appliedCount"])

    def test_values_not_present_in_note_are_ignored(self) -> None:
        table = self._table("格式为YYYYMMDD")

        audit = _enrich_field_semantics(
            [table],
            lambda _messages: {
                "fields": [
                    {
                        "path": "2132.requestFields[0]",
                        "requiredWhen": "当交易类型为01时必填",
                        "enumValues": [
                            {"code": "01", "meaning": "转账"},
                            {"code": "02", "meaning": "现金"},
                        ],
                    }
                ]
            },
        )

        field = table["requestFields"][0]
        self.assertNotIn("requiredWhen", field)
        self.assertNotIn("enumValues", field)
        self.assertEqual(0, audit["appliedCount"])

    def test_rule_derived_keys_are_never_overwritten(self) -> None:
        table = self._table("格式为YYYYMMDD", formatHint="YYYYMMDD")

        _enrich_field_semantics(
            [table],
            lambda _messages: {
                "fields": [
                    {
                        "path": "2132.requestFields[0]",
                        "formatHint": "YYYYMMDD",
                    }
                ]
            },
        )

        self.assertEqual("YYYYMMDD", table["requestFields"][0]["formatHint"])

    def test_switch_off_skips_model_call(self) -> None:
        table = self._table("格式为YYYYMMDD")
        calls: list[Any] = []

        with patch.dict("os.environ", {"IR_FIELD_SEMANTICS": "off"}, clear=True):
            audit = _enrich_field_semantics(
                [table], lambda messages: calls.append(messages) or {"fields": []}
            )

        self.assertFalse(audit["enabled"])
        self.assertEqual([], calls)


class PromptAndStatisticsTests(unittest.TestCase):
    def test_artifact_records_prompt_version_and_task_statistics(self) -> None:
        fake = RoutedFakeLLM()

        artifact = extract_document_to_ir(DOCUMENT, llm_callable=fake)

        self.assertEqual(PROMPT_VERSION, artifact["promptVersion"])
        self.assertIn(
            f"[IR_PROMPT_VERSION:{PROMPT_VERSION}]",
            fake.messages[0][0]["content"],
        )
        stats = artifact["extractionStats"]
        self.assertEqual(PROMPT_VERSION, stats["promptVersion"])
        self.assertGreater(stats["totalAttempts"], 0)
        self.assertGreaterEqual(stats["successRate"], 0.0)
        self.assertLessEqual(stats["successRate"], 1.0)
        self.assertGreaterEqual(stats["retryRate"], 0.0)
        self.assertLessEqual(stats["retryRate"], 1.0)


if __name__ == "__main__":
    unittest.main()
