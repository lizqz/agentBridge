"""Node 3: deterministic generation decisions with optional enum-only choices."""

from __future__ import annotations

import argparse
import json
import logging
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

LOGGER = logging.getLogger(__name__)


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
    """Convert a transaction code to a Java class base name.

    camelCase and delimiter-separated codes both split into words:
    ``getToken`` -> ``GetToken``, ``TX_A`` -> ``TxA``, ``query`` -> ``Query``.
    """
    parts = [item for item in re.split(r"[^A-Za-z0-9]+", value) if item]
    words: list[str] = []
    for part in parts:
        words.extend(
            re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", part)
        )
    if not words:
        words = parts
    result = "".join(
        word[:1].upper() + (word[1:].lower() if word.isupper() else word[1:])
        for word in words
    )
    if not result or result[0].isdigit():
        result = "Tx" + result
    return result


_JAVA_METHOD_KEYWORDS = frozenset(
    {
        "abstract",
        "assert",
        "boolean",
        "break",
        "byte",
        "case",
        "catch",
        "char",
        "class",
        "const",
        "continue",
        "default",
        "do",
        "double",
        "else",
        "enum",
        "extends",
        "final",
        "finally",
        "float",
        "for",
        "goto",
        "if",
        "implements",
        "import",
        "instanceof",
        "int",
        "interface",
        "long",
        "native",
        "new",
        "package",
        "private",
        "protected",
        "public",
        "return",
        "short",
        "static",
        "strictfp",
        "super",
        "switch",
        "synchronized",
        "this",
        "throw",
        "throws",
        "transient",
        "try",
        "void",
        "volatile",
        "while",
        "true",
        "false",
        "null",
        "var",
        "record",
        "sealed",
        "permits",
        "yield",
        "_",
    }
)


def _method_name(class_name: str) -> str:
    result = class_name[:1].lower() + class_name[1:]
    if result in _JAVA_METHOD_KEYWORDS:
        return "do" + class_name[:1].upper() + class_name[1:]
    return result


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


_HTTP_ROUTE_GENERIC_SEGMENTS = frozenset(
    {"api", "apis", "rest", "http", "https", "xxx", "service", "services", "gateway"}
)


def _endpoint_by_code(partial_ir: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for communication in partial_ir.get("communications") or []:
        if not isinstance(communication, dict):
            continue
        http = communication.get("http")
        if not isinstance(http, dict):
            continue
        endpoint = str(http.get("endpointPath") or "").strip()
        if not endpoint:
            continue
        for code in communication.get("transactionCodes") or []:
            if code:
                result[str(code)] = endpoint
    return result


def _route_class_candidates(endpoint: str, transaction_code: str) -> list[str]:
    path = str(endpoint or "").split("?")[0].split("#")[0]
    if "://" in path:
        remainder = path.split("://", 1)[1]
        path = "/" + remainder.split("/", 1)[1] if "/" in remainder else ""
    segments = [
        segment
        for segment in re.split(r"/+", path)
        if segment
        and not re.fullmatch(r"v\d+", segment, re.IGNORECASE)
        and segment.casefold() not in _HTTP_ROUTE_GENERIC_SEGMENTS
        and re.fullmatch(r"[A-Za-z0-9_-]+", segment)
    ]
    candidates: list[str] = []
    if segments:
        candidates.append(_java_name(segments[-1]))
    if len(segments) >= 2:
        candidates.append(_java_name("_".join(segments[-2:])))
    if len(segments) >= 3:
        candidates.append(_java_name("_".join(segments)))
    candidates.append(_java_name(transaction_code))
    unique: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in unique:
            unique.append(candidate)
    return unique


def _pick_class_base(candidates: list[str], used: set[str]) -> str:
    for candidate in candidates:
        if candidate not in used:
            return candidate
    base = candidates[0] if candidates else "Tx"
    suffix = 2
    while f"{base}{suffix}" in used:
        suffix += 1
    return f"{base}{suffix}"


def _artifact_names(partial_ir: dict[str, Any]) -> list[dict[str, Any]]:
    field_by_tx = {
        item["transactionCode"]: item for item in partial_ir["fieldTables"]
    }
    endpoints_by_code = _endpoint_by_code(partial_ir)
    results: list[dict[str, Any]] = []
    used_classes: set[str] = set()
    used_methods: set[str] = set()
    for transaction in partial_ir["transactions"]:
        transaction_code = transaction["transactionCode"]
        identifier_source = str(transaction.get("identifierSource") or "").strip()
        endpoint = endpoints_by_code.get(transaction_code, "")
        if identifier_source == "HTTP_ROUTE" and endpoint:
            class_base = _pick_class_base(
                _route_class_candidates(endpoint, transaction_code),
                used_classes,
            )
        else:
            class_base = _java_name(transaction_code)
            if class_base in used_classes:
                raise ValueError(f"交易码生成 Java 类名冲突: {class_base}")
        used_classes.add(class_base)
        api_method = _method_name(class_base)
        if api_method in used_methods:
            suffix = 2
            while f"{api_method}{suffix}" in used_methods:
                suffix += 1
            api_method = f"{api_method}{suffix}"
        used_methods.add(api_method)
        results.append(
            {
                "transactionCode": transaction_code,
                "apiContract": _api_contract(transaction, field_by_tx[transaction_code]),
                "classBaseName": class_base,
                "apiMethodName": api_method,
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

    policies = partial_ir["cryptography"]["policies"]
    has_crypto = any(
        str(policy.get("schemeId") or "").upper() not in ("", "NONE")
        for policy in policies
    )
    if has_crypto:
        add(
            "cryptoGlobalEnabled",
            "BOOLEAN",
            partial_ir["cryptography"]["globalSwitchReference"],
            [],
            "全局加解密开关引用",
        )
        for policy in policies:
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
            {
                "referenceType": "CONFIG_ITEM",
                "referenceName": "adapter.region.crypto.scheme",
            },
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


def _normalize_socket_bindings(partial_ir: dict[str, Any]) -> dict[str, Any]:
    """Fill socket metadata with the values defined by the interface document.

    The document (V2.0.4) fixes the frame as ``header(16) + length(4, big
    endian) + data`` over short connections with a 30 second timeout. Older IR
    snapshots recorded only an 8 byte length header; those are migrated here.
    Ambiguous choices (whether the length includes the header, node number)
    stay configurable in ``application.yml``.
    """
    communications = partial_ir.get("communications")
    if not isinstance(communications, list):
        return partial_ir
    # 签到交易码只属于定义了该交易的文档，不能作为通用默认值写进别的协议。
    transaction_codes = {
        str(item.get("transactionCode"))
        for item in partial_ir.get("transactions") or []
        if isinstance(item, dict)
    }
    default_sign_on = [code for code in ("BDC001",) if code in transaction_codes]
    normalized: list[Any] = []
    for communication in communications:
        if not isinstance(communication, dict):
            normalized.append(communication)
            continue
        item = dict(communication)
        if item.get("entryType") == "SOCKET":
            original = dict(item.get("socket") or {})
            socket = dict(original)
            socket.setdefault("framing", "LENGTH_PREFIXED")
            socket.setdefault("headerBytes", 16)
            socket.setdefault("lengthHeaderBytes", 4)
            socket.setdefault("byteOrder", "BIG_ENDIAN")
            socket.setdefault("lengthIncludesHeader", False)
            socket.setdefault("connectionMode", "SHORT")
            socket.setdefault("timeoutSeconds", 30)
            socket.setdefault("nodeNumber", "")
            socket.setdefault("nodeNumberBytes", 6)
            socket.setdefault("transactionTypeBytes", 1)
            socket.setdefault("transactionCodeBytes", 7)
            socket.setdefault("reservedBytes", 2)
            socket.setdefault("signOnTransactionCodes", list(default_sign_on))
            socket.setdefault("maxFrameBytes", 16 * 1024 * 1024)
            socket.setdefault("transactionCodeField", "TxCode")
            if (
                original.get("framing") == "FIXED_LENGTH"
                and original.get("fixedLengthBytes") == 8
                and "headerBytes" not in original
            ):
                socket["framing"] = "LENGTH_PREFIXED"
                socket["headerBytes"] = 16
                socket["lengthHeaderBytes"] = 4
                socket.pop("fixedLengthBytes", None)
            item["socket"] = socket
        normalized.append(item)
    return {**partial_ir, "communications": normalized}


def canonical_crypto_family(scheme_id: str) -> str:
    """把历史 schemeId 归一化为方案族 NONE/SYMMETRIC/ENVELOPE。

    只做只读映射，供生成实现（批 2-5）统一识别历史别名；当前不改写 IR，
    以免在生成实现就绪前把旧值改写成下游尚不支持的方案族。
    """
    normalized = (scheme_id or "").upper()
    if not normalized:
        return "NONE"
    if normalized == "ENVELOPE_SM2_SM4":
        return "ENVELOPE"
    if normalized == "STATIC_SM4_ECB":
        return "SYMMETRIC"
    return normalized


def _crypto_none_policy(transaction_code: str) -> dict[str, Any]:
    return {
        "transactionCode": transaction_code,
        "schemeId": "NONE",
        "enabledReference": {
            "referenceType": "CONFIG_ITEM",
            "referenceName": "adapter.crypto.enabled",
        },
        "algorithms": {
            "keyTransport": "NONE",
            "payloadCipher": "NONE",
            "mode": "NONE",
            "signature": "NONE",
        },
        "ciphertextEncoding": "NONE",
        "keyReferences": [],
    }


def _normalize_field_tables(partial_ir: dict[str, Any]) -> dict[str, Any]:
    """Every transaction needs a field table; header-only transactions get an empty one."""
    transactions = partial_ir.get("transactions")
    if not isinstance(transactions, list):
        return partial_ir
    existing = partial_ir.get("fieldTables")
    by_code = {
        item.get("transactionCode"): item
        for item in (existing if isinstance(existing, list) else [])
        if isinstance(item, dict) and item.get("transactionCode")
    }
    normalized: list[dict[str, Any]] = []
    for transaction in transactions:
        if not isinstance(transaction, dict):
            continue
        code = transaction.get("transactionCode")
        if not code:
            continue
        normalized.append(
            by_code.get(code)
            or {
                "transactionCode": code,
                "requestFields": [],
                "responseFields": [],
            }
        )
    return {**partial_ir, "fieldTables": normalized}


def _normalize_cryptography(partial_ir: dict[str, Any]) -> dict[str, Any]:
    """Fill missing crypto policies with NONE so the IR stays complete.

    The document specifies 3DES with a session key, which this schema does not
    model yet; those transactions are emitted as NONE placeholders and must be
    confirmed manually before encryption is enabled.
    """
    transactions = partial_ir.get("transactions")
    if not isinstance(transactions, list):
        return partial_ir
    existing = partial_ir.get("cryptography")
    existing = existing if isinstance(existing, dict) else {}
    policies = existing.get("policies")
    by_code = {
        item.get("transactionCode"): item
        for item in (policies if isinstance(policies, list) else [])
        if isinstance(item, dict) and item.get("transactionCode")
    }
    normalized: list[dict[str, Any]] = []
    missing = 0
    for transaction in transactions:
        if not isinstance(transaction, dict):
            continue
        code = transaction.get("transactionCode")
        if not code:
            continue
        policy = by_code.get(code)
        if policy is None:
            policy = _crypto_none_policy(code)
            missing += 1
        normalized.append(policy)
    global_ref = existing.get("globalSwitchReference")
    if not isinstance(global_ref, dict):
        global_ref = {
            "referenceType": "CONFIG_ITEM",
            "referenceName": "adapter.crypto.global-switch",
        }
    if missing:
        LOGGER.warning(
            "加密策略缺失 %d 个交易，已按 schemeId=NONE 占位；如文档要求加密需人工确认",
            missing,
        )
    return {
        **partial_ir,
        "cryptography": {
            "globalSwitchReference": global_ref,
            "policies": normalized,
        },
    }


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
    # 默认使用 CZB hades 1.5.9 工程形态（父 POM + service-api/db/service-impl）；
    # spring-boot / plain-java 作为显式可选项保留，便于回归与独立部署。
    emitter_profile = "hades"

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
    partial_ir = _normalize_socket_bindings(partial_ir)
    partial_ir = _normalize_field_tables(partial_ir)
    partial_ir = _normalize_cryptography(partial_ir)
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
