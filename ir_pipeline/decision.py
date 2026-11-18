"""Node 3: deterministic generation decisions with optional enum-only choices."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.llm import call_chat_completion
from ir_engine.common import DEFAULT_SCHEMA, load_json, write_text
from ir_pipeline import __version__
from ir_pipeline.document import contains_secret_literal, redact_secret_literals
from ir_pipeline.extractor import LLMCallable, _as_llm_response
from ir_pipeline.field_names import build_field_name_mapping
from ir_pipeline.validation import validate_complete_ir, validate_predecision_ir


@dataclass(frozen=True)
class LimitedChoiceResult:
    choice: str | None
    attempts: list[dict[str, Any]]
    pending_confirmation: dict[str, Any] | None


@dataclass(frozen=True)
class DecisionResult:
    ir: dict[str, Any]
    report: dict[str, Any]


def choose_from_enum(
    choice_id: str,
    question: str,
    options: list[str],
    evidence: str,
    *,
    llm_callable: LLMCallable = call_chat_completion,
    max_attempts: int = 3,
) -> LimitedChoiceResult:
    """Ask exactly one closed question and reject every non-enum response."""
    if not choice_id or not question:
        raise ValueError("choice_id 和 question 不能为空")
    if len(options) < 2 or len(set(options)) != len(options):
        raise ValueError("有限选择必须提供至少两个互不重复的选项")
    if max_attempts < 1:
        raise ValueError("max_attempts 必须大于等于 1")
    redacted_evidence, _ = redact_secret_literals(evidence)
    traces: list[dict[str, Any]] = []
    previous_errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        messages = [
            {
                "role": "system",
                "content": (
                    f"[IR_LIMITED_CHOICE:{choice_id}]\n"
                    "你只能做一道有限选择题。只输出 JSON 对象 "
                    '{"choice":"选项"}，不得输出解释、其他键或列表外值。'
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "question": question,
                        "options": options,
                        "evidence": redacted_evidence,
                        "previousValidationErrors": previous_errors,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        errors: list[str] = []
        try:
            response = _as_llm_response(llm_callable(messages))
            if contains_secret_literal(response.raw_content):
                errors.append("模型输出疑似包含密钥或令牌字面量")
            if response.parse_error:
                errors.append(response.parse_error)
            payload = response.data
            if not errors and (
                not isinstance(payload, dict) or set(payload) != {"choice"}
            ):
                errors.append("输出必须且只能包含 choice")
            if not errors and payload["choice"] not in options:
                errors.append("choice 不在给定枚举选项中")
        except Exception as error:  # noqa: BLE001 - provider failures follow retry policy
            errors.append(str(error))
            payload = None
        traces.append({"attempt": attempt, "passed": not errors, "errors": errors})
        if not errors:
            return LimitedChoiceResult(payload["choice"], traces, None)
        previous_errors = errors
    return LimitedChoiceResult(
        None,
        traces,
        {
            "path": f"$.limitedChoices.{choice_id}",
            "status": "待人工确认",
            "reason": "; ".join(previous_errors),
            "allowedOptions": options,
        },
    )


def _java_name(value: str) -> str:
    parts = [item for item in re.split(r"[^A-Za-z0-9]+", value) if item]
    result = "".join(item[:1].upper() + item[1:].lower() for item in parts)
    if not result or result[0].isdigit():
        result = "Tx" + result
    return result


def _method_name(class_name: str) -> str:
    return class_name[:1].lower() + class_name[1:]


def _identifier(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_.-")
    if not result or not re.match(r"[A-Za-z_]", result):
        result = "ITEM_" + result
    return result


def _api_contract(transaction: dict[str, Any], field_table: dict[str, Any]) -> str:
    name = transaction["transactionName"].casefold()
    if not field_table["responseFields"] and any(
        marker in name for marker in ("推送", "反馈", "push", "notify")
    ):
        return "PUSH_DATA"
    if any(marker in name for marker in ("提交", "办理", "操作", "submit", "operate")):
        return "OPERATE"
    return "INTERACT"


def _artifact_names(partial_ir: dict[str, Any]) -> list[dict[str, Any]]:
    field_by_tx = {
        item["transactionCode"]: item for item in partial_ir["fieldTables"]
    }
    results: list[dict[str, Any]] = []
    used_classes: set[str] = set()
    for transaction in partial_ir["transactions"]:
        transaction_code = transaction["transactionCode"]
        class_base = _java_name(transaction_code)
        if class_base in used_classes:
            raise ValueError(f"交易码生成 Java 类名冲突: {class_base}")
        used_classes.add(class_base)
        results.append(
            {
                "transactionCode": transaction_code,
                "apiContract": _api_contract(transaction, field_by_tx[transaction_code]),
                "classBaseName": class_base,
                "apiMethodName": _method_name(class_base),
                "requestClassName": class_base + "Request",
                "responseClassName": class_base + "Response",
                "interactClassName": class_base + "InteractImpl",
                "managerClassName": class_base + "Manager",
                "contextClassName": class_base + "Context",
            }
        )
    return results


def _code_mapping_seams(partial_ir: dict[str, Any]) -> list[dict[str, Any]]:
    tables_by_dimension: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for table in partial_ir["codeTables"]:
        tables_by_dimension.setdefault(table["dimensionName"], {}).setdefault(
            table["codeSetRole"], []
        ).append(table)

    seams: list[dict[str, Any]] = []
    for field_table in partial_ir["fieldTables"]:
        transaction_code = field_table["transactionCode"]
        for field in field_table["requestFields"]:
            dimension = field.get("codeDimension")
            role_tables = tables_by_dimension.get(dimension or "", {})
            sources = [
                table
                for table in role_tables.get("SOURCE", [])
                if table["scope"] == "GLOBAL"
                or transaction_code in table["transactionCodes"]
            ]
            targets = [
                table
                for table in role_tables.get("TARGET", [])
                if table["scope"] == "GLOBAL"
                or transaction_code in table["transactionCodes"]
            ]
            for source in sources:
                for target in targets:
                    target_by_meaning: dict[str, list[str]] = {}
                    for value in target["values"]:
                        target_by_meaning.setdefault(value["meaning"], []).append(value["code"])
                    mappings = []
                    unambiguous = True
                    for source_value in source["values"]:
                        candidates = target_by_meaning.get(source_value["meaning"], [])
                        if len(candidates) != 1:
                            unambiguous = False
                            break
                        mappings.append(
                            {
                                "sourceCode": source_value["code"],
                                "targetCode": candidates[0],
                            }
                        )
                    if not unambiguous or not mappings:
                        continue
                    seam_id = _identifier(
                        f"{transaction_code}_{dimension}_CODE_MAPPING"
                    )
                    seams.append(
                        {
                            "seamId": seam_id,
                            "transactionCode": transaction_code,
                            "kind": "CODE_MAPPING",
                            "direction": "REQUEST_TO_DOWNSTREAM",
                            "sourceField": f"request.{field['name']}",
                            "targetField": f"downstreamRequest.{field['name']}",
                            "dimensionName": dimension,
                            "sourceCodeSetId": source["codeSetId"],
                            "targetCodeSetId": target["codeSetId"],
                            "mappings": mappings,
                        }
                    )
    return seams


def _business_stubs(
    artifact_names: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "stubId": _identifier(f"{item['transactionCode']}_BUSINESS"),
            "transactionCode": item["transactionCode"],
            "className": item["managerClassName"],
            "methodName": "bizProcessor",
            "bodyPolicy": "EMPTY_TODO_ONLY",
            "responsibility": "人工填写已确认的业务规则；生成节点不得写入业务判断或计算",
        }
        for item in artifact_names
    ]


def _region_profile_items(
    partial_ir: dict[str, Any], seams: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    transactions = [item["transactionCode"] for item in partial_ir["transactions"]]
    items_by_reference: dict[tuple[str, str], dict[str, Any]] = {}

    def add(
        item_name: str,
        value_type: str,
        reference: dict[str, str],
        applies_to: list[str],
        description: str,
        *,
        sensitive: bool = False,
    ) -> None:
        key = (reference["referenceType"], reference["referenceName"])
        existing = items_by_reference.get(key)
        if existing:
            existing["appliesToTransactions"] = sorted(
                set(existing["appliesToTransactions"]) | set(applies_to)
            )
            existing["sensitive"] = existing["sensitive"] or sensitive
            return
        unique_name = item_name
        used_names = {item["itemName"] for item in items_by_reference.values()}
        suffix = 2
        while unique_name in used_names:
            unique_name = f"{item_name}{suffix}"
            suffix += 1
        items_by_reference[key] = {
            "itemName": unique_name,
            "valueType": value_type,
            "required": True,
            "sensitive": sensitive,
            "reference": reference,
            "appliesToTransactions": sorted(set(applies_to)),
            "description": description,
        }

    add(
        "cryptoGlobalEnabled",
        "BOOLEAN",
        partial_ir["cryptography"]["globalSwitchReference"],
        [],
        "全局加解密开关引用",
    )
    for policy in partial_ir["cryptography"]["policies"]:
        transaction_code = policy["transactionCode"]
        add(
            "cryptoEnabled",
            "BOOLEAN",
            policy["enabledReference"],
            [transaction_code],
            "地区交易加解密开关引用",
        )
        for key_reference in policy["keyReferences"]:
            names = {
                "PEER_PUBLIC_KEY": "peerPublicKeyRef",
                "SELF_PRIVATE_KEY": "selfPrivateKeyRef",
                "STATIC_SYMMETRIC_KEY": "staticSymmetricKeyRef",
            }
            add(
                names[key_reference["purpose"]],
                "STRING",
                key_reference["reference"],
                [transaction_code],
                "密钥材料的外部引用；IR 和生成源码均不保存实际值",
                sensitive=True,
            )
        deferred_settings = (
            (
                "cryptoMode",
                "ENUM",
                policy["algorithms"]["mode"],
                "分组模式待部署时按接口算法参数配置",
            ),
            (
                "ciphertextEncoding",
                "ENUM",
                policy["ciphertextEncoding"],
                "密文编码待部署时按上下游报文约定配置",
            ),
            (
                "sessionKeyLengthBytes",
                "INTEGER",
                policy.get("sessionKey", {}).get("lengthBytes"),
                "会话密钥字节数待部署时按平台密码策略配置",
            ),
        )
        for item_name, value_type, reference, description in deferred_settings:
            if isinstance(reference, dict):
                add(
                    item_name,
                    value_type,
                    reference,
                    [transaction_code],
                    description,
                )
    add(
        "cryptoScheme",
        "ENUM",
        {"referenceType": "CONFIG_ITEM", "referenceName": "adapter.region.crypto.scheme"},
        transactions,
        "地区交易加解密方案标识",
    )
    add(
        "messageFormat",
        "ENUM",
        {"referenceType": "CONFIG_ITEM", "referenceName": "adapter.region.message.format"},
        transactions,
        "地区报文格式",
    )
    add(
        "characterEncoding",
        "ENUM",
        {"referenceType": "CONFIG_ITEM", "referenceName": "adapter.region.message.charset"},
        transactions,
        "地区字符编码",
    )
    if any(item["kind"] == "CODE_MAPPING" for item in seams):
        add(
            "codeMappings",
            "MAP",
            {"referenceType": "CONFIG_ITEM", "referenceName": "adapter.region.mapping.codes"},
            transactions,
            "地区码值映射表",
        )
    add(
        "downstreamAddress",
        "URI",
        {"referenceType": "CONFIG_ITEM", "referenceName": "adapter.region.downstream.address"},
        transactions,
        "下游地址配置引用；IR 不保存真实地址",
    )
    return sorted(items_by_reference.values(), key=lambda item: item["itemName"])


def build_generation_decisions(
    partial_ir: dict[str, Any],
    *,
    base_package: str = "com.example.gjjadapter",
    module_prefix: str = "gjjadapter",
) -> dict[str, Any]:
    failures = validate_predecision_ir(partial_ir)
    if failures:
        raise ValueError("前五分组校验失败:\n- " + "\n- ".join(failures))
    artifact_names = _artifact_names(partial_ir)
    seams = _code_mapping_seams(partial_ir)
    # 根据入口类型自动选择 emitter profile：HTTP 场景走 Spring Boot（有 @RestController/@PostMapping/@RequestBody），
    # 纯 SOCKET 场景走 plain-java（无 Web 注解依赖）。
    comms = partial_ir.get("communications", [])
    is_http = any(
        isinstance(c, dict) and c.get("entryType") == "HTTP" for c in comms
    )
    emitter_profile = "spring-boot" if is_http else "plain-java"

    return {
        "project": {
            "basePackage": base_package,
            "modulePrefix": module_prefix,
            "javaVersion": "8",
            "modules": {
                "api": f"{module_prefix}-service-api",
                "db": f"{module_prefix}-db",
                "impl": f"{module_prefix}-service-impl",
            },
        },
        "emitterProfile": emitter_profile,
        "artifactNames": artifact_names,
        "adaptationSeams": seams,
        "businessStubs": _business_stubs(artifact_names),
        "regionProfileItems": _region_profile_items(partial_ir, seams),
        "persistencePlans": [
            {
                "transactionCode": transaction["transactionCode"],
                "mode": "NONE",
                "reason": "前五分组未声明持久化结构，按规则不生成表、实体或 SQL",
            }
            for transaction in partial_ir["transactions"]
        ],
    }


def decide_complete_ir(
    extraction: dict[str, Any],
    *,
    base_package: str = "com.example.gjjadapter",
    module_prefix: str = "gjjadapter",
    schema_path: Path = DEFAULT_SCHEMA,
    llm_callable: LLMCallable | None = None,
    max_field_name_attempts: int = 2,
) -> DecisionResult:
    if "partialIr" in extraction:
        if not extraction.get("complete"):
            raise ValueError("节点①仍有待人工确认项，节点③拒绝生成最终决策")
        partial_ir = extraction["partialIr"]
    else:
        partial_ir = extraction
    partial_ir, field_name_report = build_field_name_mapping(
        partial_ir,
        llm_callable=llm_callable,
        max_attempts=max_field_name_attempts,
    )
    decisions = build_generation_decisions(
        partial_ir,
        base_package=base_package,
        module_prefix=module_prefix,
    )
    complete_ir = {**partial_ir, "generationDecisions": decisions}
    failures = validate_complete_ir(complete_ir, schema_path)
    if failures:
        raise ValueError("完整 IR 校验失败:\n- " + "\n- ".join(failures))
    report = {
        "artifactVersion": __version__,
        "stage": "NODE_3_DECISION",
        "passed": True,
        "llmChoiceCount": 0,
        "fieldNameMappingCount": field_name_report["mappingCount"],
        "fieldNameMappingSources": field_name_report["bySource"],
        "fieldNameMappingUnresolved": field_name_report["unresolvedCount"],
        "fieldNameMappings": field_name_report["mappings"],
        "ruleDecisions": {
            "artifactCount": len(decisions["artifactNames"]),
            "adaptationSeamCount": len(decisions["adaptationSeams"]),
            "businessStubCount": len(decisions["businessStubs"]),
            "regionProfileItemCount": len(decisions["regionProfileItems"]),
            "persistencePlanCount": len(decisions["persistencePlans"]),
        },
        "validationErrors": [],
    }
    return DecisionResult(complete_ir, report)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="节点③：规则生成 generationDecisions")
    parser.add_argument("--input", type=Path, required=True, help="节点①提取产物 JSON")
    parser.add_argument("--output", type=Path, required=True, help="完整 IR 输出")
    parser.add_argument("--report", type=Path, help="可选的决策报告路径")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument("--base-package", default="com.example.gjjadapter")
    parser.add_argument("--module-prefix", default="gjjadapter")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        extraction = load_json(args.input)
        result = decide_complete_ir(
            extraction,
            base_package=args.base_package,
            module_prefix=args.module_prefix,
            schema_path=args.schema,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"节点③失败: {error}", file=sys.stderr)
        return 1
    write_text(
        args.output.resolve(),
        json.dumps(result.ir, ensure_ascii=False, indent=2, sort_keys=True),
    )
    if args.report:
        write_text(
            args.report.resolve(),
            json.dumps(result.report, ensure_ascii=False, indent=2, sort_keys=True),
        )
    print(
        f"节点③完成: {len(result.ir['transactions'])} 笔交易, "
        f"{len(result.ir['generationDecisions']['adaptationSeams'])} 个 seam | "
        f"{args.output.resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
