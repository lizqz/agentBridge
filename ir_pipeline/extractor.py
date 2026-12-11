"""Node 1: retrying, narrow-task LLM extraction into the first five IR groups."""

from __future__ import annotations

import argparse
import copy
import difflib
import hashlib
import json
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.llm import (
    LLMRequestError,
    LLMResponse,
    call_chat_completion,
    load_project_env,
    parse_llm_content,
)
from core.docparse import GENERIC_DEFINITION_MARKERS
from core.logging_setup import format_payload
from ir.validate_ir import check_crypto_literals
from ir_engine.common import DEFAULT_SCHEMA, write_text
from ir_pipeline import __version__
from ir_pipeline.document import (
    DocumentEvidence,
    contains_secret_literal,
    document_http_tokens,
    load_document_evidence,
)
from ir_pipeline.http_paths import semantic_endpoint_path
from ir_pipeline.table_headers import build_table_header_mapper
from ir_pipeline.validation import (
    detect_natural_language_conflicts,
    normalize_for_evidence,
    validate_group,
    validate_predecision_ir,
    validate_protocol_evidence,
)

LLMCallable = Callable[[list[dict[str, str]]], Any]
LOGGER = logging.getLogger(__name__)

_LABELED_TRANSACTION_RE = re.compile(
    r"(?:交易|接口|服务)\s*(?:代码|编码|编号|码)\s*[:：]?\s*"
    r"[`'“”\"]?([A-Za-z][A-Za-z0-9_.-]{2,31}|\d{4,8})",
    re.IGNORECASE,
)
_FIELD_HEADING_TRANSACTION_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])([A-Za-z][A-Za-z0-9_.-]{2,31}|\d{4,8})"
    r"(?![A-Za-z0-9_.-])\s*(?:请求|响应|应答|入参|出参|request|response)",
    re.IGNORECASE,
)
_TRANSACTION_HEADING_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z0-9 _\-]{0,40})"
    r"[（(]\s*([A-Za-z][A-Za-z0-9_.-]{2,31})\s*[）)]",
)
_TRANSACTION_HEADING_KEYWORDS = (
    "交易",
    "接口",
    "服务",
    "通知",
    "查询",
    "签到",
    "签退",
    "探测",
    "登记",
    "变更",
    "撤销",
    "冲正",
    "对账",
    "申请",
    "审核",
    "上传",
    "下载",
    "同步",
    "推送",
)
_SERVICE_TRANSACTION_RE = re.compile(
    r"(?:<\s*(?:service|serviceCode|jydm|jkdm|txCode)\s*>|"
    r"[\"'](?:service|serviceCode|jydm|jkdm|txCode)[\"']\s*[:=]\s*[\"'])"
    r"\s*([A-Za-z][A-Za-z0-9_.-]{2,31})",
    re.IGNORECASE,
)
_GENERIC_TRANSACTION_TOKENS = {
    "xml",
    "json",
    "char",
    "string",
    "request",
    "response",
    "head",
    "body",
    "https",
    "http",
    "socket",
    "service",
    "servicecode",
    "jydm",
    "jkdm",
    "txcode",
}
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")

#: 证据不足时的合法出口：五组抽取都允许模型明确声明“文档没有这一组”。
SKIPPED_RESULT_CONTRACT = '{"skipped": true, "reason": "文档缺少该组证据的原因"}'

#: 窄任务提示词版本号：写入系统提示与产物，便于回溯“哪版提示词产出了这份结果”。
PROMPT_VERSION = "2026-12-03.2"

#: 交易识别模型裁决开关（默认关闭，保持纯结构规则的确定性）。
TRANSACTION_ARBITRATION_ENV = "IR_TRANSACTION_ARBITRATION"

TASK_INSTRUCTIONS = {
    "transactions": """只抽取交易清单。输出 JSON 对象且顶层只能有 transactions。
transactions 每项严格包含 transactionCode、transactionName、entryType。
entryType 只能是 HTTP 或 SOCKET，必须有文档证据；不明确时不要猜测。
示例：{"transactions":[{"transactionCode":"2132","transactionName":"签到申请","entryType":"HTTP"}]}""",
    "fieldTables": """只抽取指定交易的一张字段表。输出 JSON 对象且顶层只能有 fieldTable。
fieldTable 包含 transactionCode、requestFields、responseFields。每个字段严格包含
name、description、type、required，以及有证据时的 note、codeDimension、formatHint、
enumValues。若备注或描述用“0-未确认；1-已确认”这类内联枚举声明取值，把取值结构化
写入 enumValues（每项只能有 code 和 meaning），否则省略该键。
当文档用缩进、前导省略号（如 ...data）、树形符号或“层级”列表达父子关系，或样例报文
显示字段是嵌套对象/对象数组时，父字段必须输出 subFields，子字段结构与顶层字段相同。
subFields 只允许出现在 OBJECT 或 ARRAY[OBJECT] 字段上，最多 6 层；没有层级证据时
禁止凭空编造 subFields，保持扁平输出。
type 目前只输出 {\"documentType\": \"文档原始类型\"}；targetType 由本地确定性规则归一化，不能留空。
类型映射规则（只用于理解原文，不要把 Java 类型写进 documentType）：
- 字符串、字符型、字符、C、AN、ANS、VARCHAR、CHAR -> STRING（Java String）
- 整数、整型、N、INT -> INTEGER（Java Integer）
- 长整数、LONG -> LONG（Java Long）
- 数值（有小数）、金额、DECIMAL、NUMERIC、AMOUNT -> DECIMAL（Java BigDecimal）
- 日期时间、时间戳、DATETIME、TIMESTAMP -> DATETIME（Java LocalDateTime）
- 日期、日期型、DATE -> DATE（Java LocalDate）
- 布尔、Boolean、是否、Y/N -> BOOLEAN（Java Boolean）
- 字节数组、二进制、BYTES、BINARY -> BINARY（Java byte[]）
- 数组、列表、ARRAY、LIST -> ARRAY；对象、JSON、OBJECT、MAP -> OBJECT
- 无法确定时使用 STRING（Java String），不要返回 null 或省略 targetType。
字段名保持文档原始大小写；如果表中有英文字段标识列（如英文名、Field Name、元素名、
节点属性），name 取该英文标识，中文含义写入 description；如果只有中文名称，name
保留中文原文，由决策阶段统一映射为合法 Java 字段名。required 必须是 JSON 布尔值。
示例：{"fieldTable":{"transactionCode":"2132","requestFields":[{"name":"ReqCode",
"description":"申请单编号","type":{"documentType":"string"},"required":true}],
"responseFields":[]}}""",
    "codeTables": """只抽取码值表。输出 JSON 对象且顶层只能有 codeTables。
每张表严格包含 codeSetId、dimensionName、dimensionDescription、codeSetRole、scope、
transactionCodes、values；values 每项只能有 code 和 meaning。标识、角色和作用域必须
在文档中明确，不明确时不要自行命名或猜测。
示例：{"codeTables":[{"codeSetId":"APPLY_STATUS","dimensionName":"申请单状态",
"dimensionDescription":"申请单处理状态","codeSetRole":"SOURCE","scope":"TRANSACTION",
"transactionCodes":["2132"],"values":[{"code":"0","meaning":"未确认"}]}]}""",
    "fieldSemantics": """只补全字段备注里的语义，不得改写字段名、类型、是否必填或 note 原文。
输入是待补全字段清单，每项包含 path、name、description、type、note。
只从 note 原文提取以下三项，没有依据就省略：
- formatHint：格式声明，如 YYYYMMDD、yyyy-MM-dd HH:mm:ss、0.00
- requiredWhen：条件必填原文，如“当交易类型为01时必填”
- enumValues：内联枚举，每项只能有 code 和 meaning
不得新增字段，不得把常识或推测写进来；note 里没有可结构化内容时返回 {"fields":[]}。
示例：{"fields":[{"path":"2132.requestFields[0]","formatHint":"YYYYMMDD",
"requiredWhen":"当交易类型为01时必填",
"enumValues":[{"code":"01","meaning":"转账"}]}]}""",
    "cryptography": """只抽取加解密线索。输出 JSON 对象且顶层只能有 cryptography，
其结构必须符合给定契约。只记录方案、算法、编码和密钥的配置引用名。
绝对禁止输出密钥、公钥、私钥、临时密钥或令牌的实际值；即使证据里有也不得复述。
方案不明确时不要在固定方案中猜测；文档没有加解密内容时返回
{"skipped": true, "reason": "文档未给出加解密线索"}。""",
    "communications": """只抽取通讯和入口。输出 JSON 对象且顶层只能有 communications。
每项严格包含 communicationId、transactionCodes、entryType、messageFormat、
characterEncoding、routingStrategy，并按 HTTP 或 SOCKET 仅包含对应细节对象。
所有值必须有文档证据，不明确时不要猜测；文档没有入口描述时返回
{"skipped": true, "reason": "文档未给出通讯入口描述"}。""",
}

OUTPUT_CONTRACTS: dict[str, Any] = {
    "transactions": {
        "transactions": [
            {
                "transactionCode": "string",
                "transactionName": "string",
                "entryType": "HTTP|SOCKET",
            }
        ]
    },
    "fieldTables": {
        "fieldTable": {
            "transactionCode": "string",
            "requestFields": [
                {
                    "name": "string",
                    "description": "string",
                    "type": {"documentType": "string"},
                    "required": "boolean",
                    "note": "optional string",
                    "codeDimension": "optional identifier",
                    "formatHint": "optional string",
                    "enumValues": "optional array of {code, meaning}",
                    "subFields": "optional array of the same field shape; only with nesting evidence",
                }
            ],
            "responseFields": "same item structure as requestFields",
        }
    },
    "codeTables": {
        "codeTables": [
            {
                "codeSetId": "identifier",
                "dimensionName": "identifier",
                "dimensionDescription": "string",
                "codeSetRole": "SOURCE|TARGET",
                "scope": "GLOBAL|TRANSACTION",
                "transactionCodes": ["string"],
                "values": [{"code": "string", "meaning": "string"}],
            }
        ]
    },
    "fieldSemantics": {
        "fields": [
            {
                "path": "string",
                "formatHint": "optional string",
                "requiredWhen": "optional string",
                "enumValues": "optional array of {code, meaning}",
            }
        ]
    },
    "cryptography": {
        "cryptography": {
            "globalSwitchReference": {
                "referenceType": "CONFIG_ITEM|ENV_VAR|KEY_ALIAS",
                "referenceName": "reference only, never a value",
            },
            "policies": [
                {
                    "transactionCode": "string",
                    "schemeId": "NONE|ENVELOPE_SM2_SM4|STATIC_SM4_ECB",
                    "enabledReference": {
                        "referenceType": "CONFIG_ITEM|ENV_VAR|KEY_ALIAS",
                        "referenceName": "reference only",
                    },
                    "algorithms": {
                        "keyTransport": "NONE|SM2",
                        "payloadCipher": "NONE|SM4",
                        "mode": "NONE|ECB|CBC|GCM",
                        "signature": "NONE|SM2|SM3_WITH_SM2",
                    },
                    "ciphertextEncoding": "NONE|BASE64|HEX",
                    "keyReferences": [
                        {
                            "purpose": "PEER_PUBLIC_KEY|SELF_PRIVATE_KEY|STATIC_SYMMETRIC_KEY",
                            "reference": {
                                "referenceType": "CONFIG_ITEM|ENV_VAR|KEY_ALIAS",
                                "referenceName": "reference only",
                            },
                        }
                    ],
                    "sessionKey": {
                        "perMessage": "boolean",
                        "lengthBytes": "integer",
                    },
                }
            ],
        }
    },
    "communications": {
        "communications": [
            {
                "communicationId": "identifier",
                "transactionCodes": ["string"],
                "entryType": "HTTP|SOCKET",
                "messageFormat": "JSON|XML",
                "characterEncoding": "UTF-8|GBK",
                "routingStrategy": "METHOD_LEVEL|TRANSACTION_CODE|DIRECT_MANAGER",
                "http_or_socket": "exactly one matching detail object",
            }
        ]
    },
}


@dataclass
class TaskTrace:
    task_id: str
    attempt: int
    passed: bool
    errors: list[str]
    response_sha256: str | None = None
    reused: bool = False
    skipped: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "attempt": self.attempt,
            "passed": self.passed,
            "errors": self.errors,
            "responseSha256": self.response_sha256,
            "reused": self.reused,
            "skipped": self.skipped,
        }


@dataclass
class PendingConfirmation:
    path: str
    task_id: str
    reason: str
    attempts: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "taskId": self.task_id,
            "status": "待人工确认",
            "reason": self.reason,
            "attempts": self.attempts,
        }


@dataclass
class ExtractionContext:
    traces: list[TaskTrace] = field(default_factory=list)
    pending: list[PendingConfirmation] = field(default_factory=list)


def _append_pending_reason(
    pending: list[PendingConfirmation],
    path: str,
    task_id: str,
    reason: str,
) -> None:
    """Append a pending item, merging into an existing one for the same path."""
    for item in pending:
        if item.path == path and item.task_id == task_id:
            if reason not in item.reason:
                item.reason = f"{item.reason}；{reason}"
            return
    pending.append(PendingConfirmation(path, task_id, reason, 1))


def _unidentified_field_tables(
    evidence: DocumentEvidence,
) -> list[PendingConfirmation]:
    """Report field tables that have neither a transaction code nor an endpoint.

    这些表以前会被静默跳过：既进不了交易清单，也不会出现在待确认项里。
    这里显式列出章节标题与表序号，让使用者能补交易码/接口地址后重跑。
    """
    tables = [
        table
        for table in evidence.field_tables
        if not str(table.get("transactionCode") or "").strip()
    ]
    if not tables:
        return []
    labels: list[str] = []
    for table in tables:
        label = str(table.get("title") or "").strip() or (
            f"表格 {table.get('tableIndex')}"
        )
        if label not in labels:
            labels.append(label)
    reason = (
        f"文档中有 {len(tables)} 张字段表既没有交易码，也没有接口地址，"
        "所在章节标题也无法提供稳定编号，因此无法确定其接口归属；"
        "字段内容已保留在文档证据中，请补充交易码、接口地址或章节编号后重跑。"
        "涉及章节：" + "、".join(labels[:5]) + ("等" if len(labels) > 5 else "")
    )
    return [PendingConfirmation("$.fieldTables", "fieldTables", reason, 0)]


def _has_interface_evidence(evidence: DocumentEvidence) -> bool:
    """Return whether the document contains anchors worth sending to the LLM.

    A DOCX can be a project/network plan that merely mentions "interface" many
    times while containing no interface contract. Sending such a document
    through all five narrow tasks only adds retries and eventually produces an
    opaque empty-result error. This preflight deliberately accepts only strong
    contract anchors and leaves ambiguous interface prose to the model.
    """
    if evidence.field_tables or evidence.samples or evidence.code_tables:
        return True
    if _discovered_transaction_codes(evidence):
        return True
    text = evidence.text
    strong_patterns = (
        r"<\s*(?:service|serviceCode|jydm|jkdm|txCode)\b",
        r"(?:交易|接口|服务)\s*(?:代码|编码|编号|码)\s*[:：]",
        r"(?:请求|响应|应答)\s*(?:参数|报文|内容|字段)",
        r"(?:字段名|字段名称|参数名|参数名称|节点属性)\b",
        r"(?:endpoint|content[- ]?type|message[- ]?format|routing[- ]?strategy)",
        r"https?://[^\s]+(?:/api|/open|/service|interface)",
    )
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in strong_patterns)


def _as_llm_response(value: Any) -> LLMResponse:
    if isinstance(value, LLMResponse):
        return value
    if isinstance(value, str):
        return parse_llm_content(value)
    if isinstance(value, (dict, list)):
        rendered = json.dumps(value, ensure_ascii=False)
        return LLMResponse(raw_content=rendered, content=rendered, data=value)
    raise TypeError("LLM 调用必须返回 LLMResponse、JSON 文本、dict 或 list")


def _append_note(item: dict[str, Any], text: str) -> None:
    existing = str(item.get("note", "")).strip()
    item["note"] = f"{existing}；{text}" if existing else text


def _normalize_model_payload(task_id: str, payload: Any) -> Any:
    """Normalize documented provider aliases without inventing missing facts."""
    if not isinstance(payload, dict):
        return payload
    normalized = copy.deepcopy(payload)
    base_task = task_id.split(":", 1)[0]

    if base_task == "fieldTables":
        table = normalized.get("fieldTable")
        if isinstance(table, dict):
            for direction in ("requestFields", "responseFields"):
                fields = table.get(direction)
                if not isinstance(fields, list):
                    continue
                for field in fields:
                    if not isinstance(field, dict):
                        continue
                    dimension = field.get("codeDimension")
                    if dimension and not _IDENTIFIER_RE.fullmatch(str(dimension)):
                        _append_note(field, f"原文码值说明：{dimension}")
                        field.pop("codeDimension", None)

    elif base_task == "cryptography":
        crypto = normalized.get("cryptography")
        if isinstance(crypto, dict):
            def normalize_reference(value: Any) -> None:
                if not isinstance(value, dict):
                    return
                aliases = {
                    "ENV_VAR": "ENVIRONMENT_VARIABLE",
                    "KEY_ALIAS": "SECRET_ALIAS",
                }
                reference_type = value.get("referenceType")
                if reference_type in aliases:
                    value["referenceType"] = aliases[reference_type]

            normalize_reference(crypto.get("globalSwitchReference"))
            for policy in crypto.get("policies", []):
                if not isinstance(policy, dict):
                    continue
                normalize_reference(policy.get("enabledReference"))
                for key_reference in policy.get("keyReferences", []):
                    if isinstance(key_reference, dict):
                        normalize_reference(key_reference.get("reference"))

    elif base_task == "communications":
        communications = normalized.get("communications")
        if isinstance(communications, list):
            for item in communications:
                if not isinstance(item, dict):
                    continue
                aliases = {
                    "HTTP_JSON": "JSON",
                    "APPLICATION_JSON": "JSON",
                    "APPLICATION_XML": "XML",
                    "UTF8": "UTF-8",
                    "GBK2312": "GBK",
                }
                for key in ("entryType", "messageFormat", "characterEncoding"):
                    if item.get(key) in aliases:
                        item[key] = aliases[item[key]]
                http = item.get("http")
                if not isinstance(http, dict):
                    continue
                if not http.get("endpointPath") and http.get("url"):
                    parsed = urlparse(str(http["url"]))
                    if parsed.path:
                        http["endpointPath"] = parsed.path
                if not http.get("contentType"):
                    format_value = item.get("messageFormat")
                    if format_value == "JSON":
                        http["contentType"] = "application/json"
                    elif format_value == "XML":
                        http["contentType"] = "application/xml"
                http.pop("url", None)
                http.pop("queryParameters", None)
    return normalized


def _is_skipped_payload(payload: Any) -> bool:
    """Recognize the explicit "no evidence for this group" answer."""
    if not isinstance(payload, dict):
        return False
    if payload.get("skipped") is not True:
        return False
    return set(payload) <= {"skipped", "reason"}


def _task_statistics(traces: list[TaskTrace]) -> dict[str, Any]:
    """Summarize per-task attempts so prompt/retry behaviour is observable."""
    tasks: dict[str, dict[str, Any]] = {}
    for trace in traces:
        entry = tasks.setdefault(
            trace.task_id,
            {"attempts": 0, "retries": 0, "passed": False, "reused": False},
        )
        entry["attempts"] += 1
        entry["passed"] = bool(trace.passed)
        entry["reused"] = entry["reused"] or trace.reused
    total_attempts = 0
    total_retries = 0
    passed_count = 0
    for entry in tasks.values():
        entry["retries"] = 0 if entry["reused"] else max(0, entry["attempts"] - 1)
        total_attempts += entry["attempts"]
        total_retries += entry["retries"]
        passed_count += 1 if entry["passed"] else 0
    task_count = len(tasks)
    return {
        "promptVersion": PROMPT_VERSION,
        "taskCount": task_count,
        "passedCount": passed_count,
        "successRate": round(passed_count / task_count, 4) if task_count else 0.0,
        "totalAttempts": total_attempts,
        "totalRetries": total_retries,
        "retryRate": (
            round(total_retries / total_attempts, 4) if total_attempts else 0.0
        ),
        "tasks": tasks,
    }


def _transaction_arbitration_enabled() -> bool:
    load_project_env()
    value = str(os.getenv(TRANSACTION_ARBITRATION_ENV, "")).strip().casefold()
    return value in {"1", "true", "on", "yes", "enable", "enabled"}


_TRANSACTION_ARBITRATION_PROMPT = (
    "你是接口协议文档的交易识别裁决器。"
    "只判断给定候选中哪些是真正的业务交易，哪些只是共享数据包、报文结构或文档片段。"
    "不得新增候选、不得改写 transactionCode，拿不准时保留（keep=true）。"
    '只输出 JSON：{"decisions":[{"transactionCode":"2132","keep":true,'
    '"kind":"TRANSACTION","reason":"章节标题声明为签到交易"}]}。'
    "kind 只能是 TRANSACTION、SHARED_PAYLOAD、DOCUMENT_STRUCTURE、NOT_TRANSACTION。"
)


def _arbitrate_transactions(
    transactions: list[dict[str, Any]],
    evidence: DocumentEvidence,
    llm_callable: LLMCallable,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Let the model veto phantom transactions behind an explicit switch.

    Conservative by design: only candidates the model explicitly marks as
    non-transaction are dropped, and any failure keeps the rule-based list.
    """
    candidates: list[dict[str, Any]] = []
    for item in transactions:
        if not isinstance(item, dict) or not item.get("transactionCode"):
            continue
        code = str(item["transactionCode"])
        snippets = [
            paragraph.strip()[:160]
            for paragraph in evidence.paragraphs
            if code in paragraph
        ][:2]
        candidates.append(
            {
                "transactionCode": code,
                "transactionName": item.get("transactionName", ""),
                "identifierSource": item.get("identifierSource", "TRANSACTION_CODE"),
                "headingSnippets": snippets,
            }
        )
    audit: dict[str, Any] = {
        "enabled": True,
        "status": "skipped",
        "candidateCount": len(candidates),
        "droppedCodes": [],
        "reason": "没有候选交易，未调用模型",
    }
    if not candidates:
        return transactions, audit
    messages = [
        {"role": "system", "content": _TRANSACTION_ARBITRATION_PROMPT},
        {
            "role": "user",
            "content": "候选交易：\n"
            + json.dumps(candidates, ensure_ascii=False, indent=2),
        },
    ]
    try:
        raw = llm_callable(messages)
        if isinstance(raw, LLMResponse):
            response = raw
        elif isinstance(raw, str):
            response = parse_llm_content(raw)
        elif isinstance(raw, (dict, list)):
            rendered = json.dumps(raw, ensure_ascii=False)
            response = LLMResponse(
                raw_content=rendered, content=rendered, data=raw
            )
        else:
            raise TypeError("裁决调用必须返回 LLMResponse、JSON 文本、dict 或 list")
    except Exception as error:  # 裁决是可选增强，失败不影响规则结果
        LOGGER.warning("交易裁决调用失败，保留规则结果 error=%s", error)
        audit["status"] = "error"
        audit["reason"] = str(error)[:200]
        return transactions, audit
    decisions = (
        response.data.get("decisions")
        if isinstance(response.data, dict)
        else None
    )
    if not isinstance(decisions, list):
        LOGGER.warning("交易裁决输出格式无效，保留规则结果")
        audit["status"] = "invalid"
        audit["reason"] = response.parse_error or "缺少 decisions 列表"
        return transactions, audit
    dropped: dict[str, str] = {}
    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        code = str(decision.get("transactionCode") or "")
        kind = str(decision.get("kind") or "").strip().upper()
        if (
            code
            and decision.get("keep") is False
            and kind in {"SHARED_PAYLOAD", "DOCUMENT_STRUCTURE", "NOT_TRANSACTION"}
        ):
            dropped[code] = str(decision.get("reason") or "")[:200]
    kept = [
        item
        for item in transactions
        if str(item.get("transactionCode") or "") not in dropped
    ]
    audit["status"] = "ok"
    audit["droppedCodes"] = sorted(dropped)
    audit["reason"] = "; ".join(
        f"{code}: {reason}" for code, reason in sorted(dropped.items())
    )[:500]
    if dropped:
        LOGGER.info(
            "交易裁决剔除候选 dropped=%s kept=%d", sorted(dropped), len(kept)
        )
    return kept, audit


def infer_target_type(source_type: str) -> str:
    """Map a document type description to a schema targetType enum.

    The mapping is deliberately deterministic and conservative. Unknown or
    missing descriptions use STRING so heterogeneous documents do not lose the
    required targetType property; the original text remains in documentType.
    """
    source = str(source_type or "").strip()
    if not source or source.casefold() in {"null", "none", "unknown", "未明确", "文档未明确"}:
        return "STRING"
    normalized = re.sub(r"\s+", "", source).replace("（", "(").replace("）", ")")
    upper = normalized.upper()
    tokens = set(re.findall(r"[A-Z]+", upper))

    if (
        any(marker in normalized for marker in ("日期时间", "时间戳", "日期时刻"))
        or "DATETIME" in upper
        or "TIMESTAMP" in upper
    ):
        return "DATETIME"
    if any(marker in normalized for marker in ("字节数组", "二进制")) or any(
        marker in upper for marker in ("BYTES", "BINARY", "BYTE[]")
    ):
        return "BINARY"
    if any(marker in normalized for marker in ("金额", "小数", "数值")) or any(
        marker in upper for marker in ("DECIMAL", "NUMERIC", "NUMBER", "AMOUNT", "BIGDECIMAL")
    ):
        return "DECIMAL"
    if any(marker in normalized for marker in ("长整数", "长整型")) or "LONG" in tokens:
        return "LONG"
    if (
        any(marker in normalized for marker in ("布尔", "是否"))
        or upper in {"BOOL", "BOOLEAN", "Y/N", "YES/NO", "TRUE/FALSE"}
    ):
        return "BOOLEAN"
    if any(marker in normalized for marker in ("整数", "整型")) or any(
        marker in tokens for marker in ("INT", "INTEGER", "N")
    ):
        return "INTEGER"
    if any(marker in normalized for marker in ("日期", "日期型")) or "DATE" in tokens:
        return "DATE"
    if any(marker in normalized for marker in ("数组", "列表")) or any(
        marker in tokens for marker in ("ARRAY", "LIST")
    ):
        return "ARRAY"
    if any(marker in normalized for marker in ("对象",)) or any(
        marker in tokens for marker in ("OBJECT", "JSON", "MAP")
    ):
        return "OBJECT"
    if (
        any(marker in normalized for marker in ("字符串", "字符型", "字符"))
        or upper in {"C", "AN", "ANS"}
        or "CHAR" in upper
        or "VARCHAR" in upper
        or "STRING" in upper
        or "TEXT" in upper
    ):
        return "STRING"
    return "STRING"


def _document_type(document_type: str) -> dict[str, Any]:
    original = str(document_type or "").strip() or "文档未明确"
    compact = re.sub(r"\s+", "", original).replace("（", "(").replace("）", ")")
    lowered = compact.casefold()
    result: dict[str, Any] = {"documentType": original}
    target_type = infer_target_type(original)
    char_match = re.fullmatch(
        r"(?:char|varchar|string|text|c|an|ans)(?:\((\d+)\))?", lowered
    )
    decimal_match = re.match(
        r"(?:number|numeric|decimal|amount)(?:\((\d+)(?:,(\d+))?\))?", lowered
    )
    if char_match:
        result["targetType"] = target_type
        if char_match.group(1):
            result["length"] = int(char_match.group(1))
    elif decimal_match:
        result["targetType"] = target_type
        if decimal_match.group(1):
            result["precision"] = int(decimal_match.group(1))
        if decimal_match.group(2):
            result["scale"] = int(decimal_match.group(2))
    else:
        result["targetType"] = target_type
    if target_type == "ARRAY":
        result["itemType"] = "OBJECT"
    return result


MAX_FIELD_NESTING_DEPTH = 6
_FIELD_REQUIRED_KEYS = {"name", "description", "type", "required"}
_FIELD_OPTIONAL_KEYS = {"note", "codeDimension", "formatHint", "enumValues"}


def _normalize_enum_values(value: Any, path: str) -> list[dict[str, str]]:
    """Validate inline enum values returned by the model or parsed by rules."""
    if not isinstance(value, list):
        raise TypeError(f"{path} 必须是数组")
    values: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict) or set(item) != {"code", "meaning"}:
            raise ValueError(f"{path}[{index}] 只能包含 code/meaning")
        code = str(item["code"]).strip()
        meaning = str(item["meaning"]).strip()
        if not code or not meaning:
            raise ValueError(f"{path}[{index}] 的 code/meaning 不能为空")
        if code in seen:
            continue
        seen.add(code)
        values.append({"code": code, "meaning": meaning})
    if len(values) < 2:
        raise ValueError(f"{path} 去重后不足两个码值")
    return values


def _normalize_field_item(item: Any, path: str, depth: int = 0) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise TypeError(f"{path} 必须是对象")
    if not _FIELD_REQUIRED_KEYS.issubset(item) or set(item) - _FIELD_REQUIRED_KEYS - _FIELD_OPTIONAL_KEYS - {"subFields"}:
        raise ValueError(f"{path} 字段键不符合窄任务契约")
    if not isinstance(item["required"], bool):
        raise TypeError(f"{path}.required 必须是布尔值")
    name = str(item["name"]).strip()
    if not name:
        raise ValueError(f"{path}.name 不能为空")
    raw_type = item["type"]
    if not isinstance(raw_type, dict) or set(raw_type) != {"documentType"}:
        raise ValueError(f"{path}.type 只能包含 documentType")
    normalized: dict[str, Any] = {
        "name": name,
        "description": item["description"],
        "type": _document_type(raw_type["documentType"]),
        "required": item["required"],
    }
    for key in _FIELD_OPTIONAL_KEYS:
        if key in item and item[key] not in (None, ""):
            normalized[key] = item[key]
    if "enumValues" in normalized:
        normalized["enumValues"] = _normalize_enum_values(
            normalized["enumValues"], f"{path}.enumValues"
        )

    sub_fields = item.get("subFields")
    if sub_fields in (None, []):
        return normalized
    if not isinstance(sub_fields, list):
        raise TypeError(f"{path}.subFields 必须是数组")
    target_type = normalized["type"].get("targetType")
    if target_type not in ("OBJECT", "ARRAY"):
        raise ValueError(
            f"{path} 声明了 subFields，但类型为 {target_type}；"
            "嵌套字段只允许 OBJECT 或 ARRAY"
        )
    if target_type == "ARRAY" and normalized["type"].get("itemType") != "OBJECT":
        raise ValueError(
            f"{path} 是 ARRAY 但 itemType 不是 OBJECT，不能声明 subFields"
        )
    if depth >= MAX_FIELD_NESTING_DEPTH:
        raise ValueError(
            f"{path}.subFields 嵌套层级超过上限 {MAX_FIELD_NESTING_DEPTH}"
        )
    children: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for index, child in enumerate(sub_fields):
        normalized_child = _normalize_field_item(
            child, f"{path}.subFields[{index}]", depth + 1
        )
        if normalized_child["name"] in seen_names:
            raise ValueError(
                f"{path}.subFields 存在重复字段 {normalized_child['name']}"
            )
        seen_names.add(normalized_child["name"])
        children.append(normalized_child)
    normalized["subFields"] = children
    return normalized


def _normalize_field_table(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("fieldTable 必须是对象")
    if set(value) != {"transactionCode", "requestFields", "responseFields"}:
        raise ValueError("fieldTable 键必须严格为 transactionCode/requestFields/responseFields")
    result = {"transactionCode": value["transactionCode"]}
    for direction in ("requestFields", "responseFields"):
        fields = value.get(direction)
        if not isinstance(fields, list):
            raise TypeError(f"{direction} 必须是数组")
        result[direction] = [
            _normalize_field_item(item, f"{direction}[{index}]")
            for index, item in enumerate(fields)
        ]
    return result


def _structured_entry_type(evidence: DocumentEvidence) -> str | None:
    text = evidence.text.casefold()
    has_http = bool(re.search(r"\bhttps?\b|rest(?:ful)?", text))
    has_socket = bool(re.search(r"\bsocket\b|\btcp\b|长连接|短连接", text))
    if has_http != has_socket:
        return "HTTP" if has_http else "SOCKET"
    return None


def _strip_headline_prefix(value: str) -> str:
    """Drop a leading section number such as '2.1' together with its separator."""
    return re.sub(
        r"^\s*\d+(?:[.．]\d+)*\s*[.．、,，:：]?\s*", "", value
    ).strip()


def _transaction_name(evidence: DocumentEvidence, transaction_code: str) -> str:
    for table in evidence.field_tables:
        if str(table.get("transactionCode") or "") != transaction_code:
            continue
        if str(table.get("identifierSource") or "") not in {
            "HTTP_ROUTE",
            "SECTION",
            "SECTION_HEADING",
        }:
            continue
        title = str(table.get("title", "")).strip()
        name = _strip_headline_prefix(title)
        name = re.sub(r"\s*(?:请求内容|应答内容)$", "", name).strip()
        if name:
            return name
    escaped = re.escape(transaction_code)
    candidates: list[str] = []
    for index, paragraph in enumerate(evidence.paragraphs):
        match = re.search(rf"(.+?)[（(]\s*{escaped}\s*[）)]", paragraph, re.IGNORECASE)
        if match:
            name = _strip_headline_prefix(match.group(1))
            if name and not any(
                marker in paragraph
                for marker in ("HYPERLINK", "删除", "修改", "新增", "调整")
            ):
                candidates.append(name)
        if not re.search(escaped, paragraph, re.IGNORECASE):
            continue
        for nearby in evidence.paragraphs[index : index + 4]:
            labeled_name = re.search(
                r"(?:交易|接口|服务)名称\s*[:：]\s*[`'“”\"]?([^`'“”\"]+)",
                nearby,
                re.IGNORECASE,
            )
            if labeled_name:
                return labeled_name.group(1).strip()
        if re.search(escaped, paragraph, re.IGNORECASE):
            for nearby in reversed(evidence.paragraphs[max(0, index - 8) : index]):
                normalized = nearby.casefold()
                if (
                    "接口" in nearby
                    and nearby.strip() not in {"接口", "接口代码", "接口名称"}
                    and not any(
                        marker in normalized
                        for marker in (
                            "接口地址",
                            "接口说明",
                            "接口定义",
                            "请求方式",
                            "请求参数",
                            "调用",
                            "提供",
                            "报文",
                            "说明：",
                            "说明:",
                        )
                    )
                ):
                    name = _strip_headline_prefix(nearby)
                    if name:
                        candidates.append(name)
    if not candidates:
        for table in evidence.field_tables:
            if str(table.get("transactionCode", "")).strip() != transaction_code:
                continue
            title = str(table.get("title", "")).strip()
            name = _strip_headline_prefix(title)
            name = re.sub(r"\s*(?:请求内容|应答内容)$", "", name).strip()
            if name:
                candidates.append(name)
    return candidates[-1] if candidates else transaction_code


def _discovered_transaction_codes(evidence: DocumentEvidence) -> list[str]:
    codes: list[str] = []
    document_text = "\n".join(evidence.paragraphs)

    def add(raw_code: Any) -> None:
        code = str(raw_code or "").strip()
        if code and code.casefold() not in {item.casefold() for item in codes}:
            codes.append(code)

    for table in evidence.field_tables:
        add(table.get("transactionCode"))
    for sample in evidence.samples:
        add(sample.get("interfaceCode"))
    for paragraph in evidence.paragraphs:
        for match in _LABELED_TRANSACTION_RE.finditer(paragraph):
            candidate = match.group(1)
            if candidate.casefold() not in _GENERIC_TRANSACTION_TOKENS:
                add(candidate)
        for match in _FIELD_HEADING_TRANSACTION_RE.finditer(paragraph):
            candidate = match.group(1)
            if candidate.casefold() in _GENERIC_TRANSACTION_TOKENS:
                continue
            if any(character.isdigit() for character in candidate) or (
                candidate.upper() == candidate
                and len(candidate) >= 4
                and paragraph.strip().startswith(candidate)
            ):
                add(candidate)
        for match in _TRANSACTION_HEADING_RE.finditer(paragraph):
            name = match.group(1).strip()
            candidate = match.group(2)
            if not name or candidate.casefold() in _GENERIC_TRANSACTION_TOKENS:
                continue
            if not any(keyword in name for keyword in _TRANSACTION_HEADING_KEYWORDS):
                continue
            # 括号里只有自然语言单词（如“令牌（Token）”）时不是交易码。
            if not (
                any(character.isdigit() for character in candidate)
                or candidate.isupper()
            ):
                continue
            if any(
                marker in paragraph
                for marker in ("删除", "修改", "新增", "调整", "版本变更")
            ):
                continue
            add(candidate)
        # Text-only DOCX exports commonly retain XML service tags but lose
        # the surrounding table. Treat a service value as a transaction only
        # when it is also present in a URL/path, avoiding arbitrary XML tags.
        service_matches = [
            match.group(1)
            for match in _SERVICE_TRANSACTION_RE.finditer(paragraph)
        ]
        for candidate in service_matches:
            if candidate.casefold() in _GENERIC_TRANSACTION_TOKENS:
                continue
            if re.search(
                rf"[/?&]{re.escape(candidate)}(?:[/?&\s]|$)",
                document_text,
                re.IGNORECASE,
            ):
                add(candidate)
    for token in document_http_tokens(evidence.paragraphs):
        add(token.upper())
    return codes


def _identifier_source(evidence: DocumentEvidence, code: str) -> str:
    for table in evidence.field_tables:
        if str(table.get("transactionCode") or "") != code:
            continue
        source = str(table.get("identifierSource") or "").strip()
        if source:
            return source
    if code.startswith("SECTION_"):
        return "SECTION_HEADING"
    if any(
        token.casefold() == code.casefold()
        for token in document_http_tokens(evidence.paragraphs)
    ):
        return "HTTP_ROUTE"
    return "TRANSACTION_CODE"


def _structured_transactions(evidence: DocumentEvidence) -> list[dict[str, Any]]:
    transaction_codes = _discovered_transaction_codes(evidence)
    if not evidence.field_tables:
        # A single service endpoint in a text-only DOCX is a sufficiently
        # strong transaction anchor. For larger unstructured documents, leave
        # extraction to the LLM so revision-history codes are not promoted to
        # real transactions accidentally.
        if len(transaction_codes) != 1:
            return []
        candidate = transaction_codes[0]
        has_service_anchor = any(
            _SERVICE_TRANSACTION_RE.search(paragraph)
            and candidate.casefold() in paragraph.casefold()
            for paragraph in evidence.paragraphs
        )
        if not has_service_anchor:
            return []
    entry_type = _structured_entry_type(evidence)
    transactions: list[dict[str, Any]] = []
    for code in transaction_codes:
        transaction = {
            "transactionCode": code,
            "transactionName": _transaction_name(evidence, code),
            "identifierSource": _identifier_source(evidence, code),
        }
        if entry_type:
            transaction["entryType"] = entry_type
        transactions.append(transaction)
    return transactions


def _section_transaction_candidates(
    evidence: DocumentEvidence,
) -> list[dict[str, Any]]:
    entry_type = _structured_entry_type(evidence)
    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for table in evidence.field_tables:
        code = str(table.get("transactionCode", "")).strip()
        if not code.startswith("SECTION_") or code in seen:
            continue
        seen.add(code)
        title = str(table.get("title", "")).strip()
        name = re.sub(
            r"^\s*\d+(?:[.．]\d+)*\s*[.．、,，:：]?\s*", "", title
        ).strip()
        name = re.sub(r"\s*(?:请求内容|应答内容)$", "", name).strip()
        candidate: dict[str, Any] = {
            "transactionCode": code,
            "transactionName": name or code,
            "identifierSource": "SECTION_HEADING",
        }
        if entry_type:
            candidate["entryType"] = entry_type
        candidates.append(candidate)
    return candidates


def _table_section(title: str, fallback: Any) -> str:
    match = re.search(r"(?<!\d)(\d+)\.(\d+)(?!\d)", title)
    if match:
        return f"{match.group(1)}_{match.group(2)}"
    return f"TABLE_{fallback}"


def _structured_code_tables(
    evidence: DocumentEvidence,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    code_tables: list[dict[str, Any]] = []
    dimensions_by_section: dict[str, str] = {}
    used_ids: dict[str, int] = {}
    for table in evidence.code_tables:
        title = str(table.get("title", "")).strip() or "文档码值表"
        section = _table_section(title, table.get("tableIndex", len(code_tables)))
        dimension_name = f"DIMENSION_{section}"
        dimensions_by_section[section.replace("_", ".")] = dimension_name
        # 文档章节号常由 Word 自动编号提供，纯文本里只剩下“业务类型”这样的标题，
        # 因此同时用维度名称建立索引，供“详见 6.2 业务类型”这类备注命中。
        for name in {
            title,
            re.sub(r"^\d+(?:\.\d+)*\s*", "", title).strip(),
        }:
            if name:
                dimensions_by_section.setdefault(name, dimension_name)
        rows = table.get("rows", [])
        # 记录键可能带 "#2" 去重后缀（“代码/名称/代码/名称”双栏排版），
        # 所以按首行键的相邻位置配对，而不是只取第一个“代码”列。
        record_keys = list(rows[0].keys()) if rows else [
            str(item).strip() for item in table.get("headers", [])
        ]

        def is_code_header(key: str) -> bool:
            base = key.split("#")[0].strip()
            return base != "序号" and (
                base == "码"
                or any(marker in base for marker in ("代码", "编码", "编号", "码值"))
            )

        def is_name_header(key: str) -> bool:
            base = key.split("#")[0].strip()
            return any(marker in base for marker in ("名称", "描述", "含义"))

        pairs = [
            (record_keys[index], record_keys[index + 1])
            for index in range(len(record_keys) - 1)
            if is_code_header(record_keys[index])
            and is_name_header(record_keys[index + 1])
        ]
        if not pairs:
            continue
        values = []
        for row in rows:
            for code_key, meaning_key in pairs:
                code = str(row.get(code_key, "")).strip()
                meaning = str(row.get(meaning_key, "")).strip()
                if code and meaning:
                    values.append({"code": code, "meaning": meaning})
        if not values:
            continue
        base_id = f"SOURCE_{section}"
        used = used_ids.get(base_id, 0) + 1
        used_ids[base_id] = used
        code_set_id = base_id if used == 1 else f"{base_id}_{used}"
        code_tables.append(
            {
                "codeSetId": code_set_id,
                "dimensionName": dimension_name,
                "dimensionDescription": title,
                "codeSetRole": "SOURCE",
                "scope": "GLOBAL",
                "transactionCodes": [],
                "values": values,
            }
        )
    return code_tables, dimensions_by_section


_LEVEL_COLUMN_KEYS = ("层级", "级别", "层次", "level", "Level", "LEVEL")
_TREE_PREFIX_RE = re.compile(r"^[│├└┌┐┘┬┴┼─]+")
_ELLIPSIS_PREFIX_RE = re.compile(r"^[.…·•●○◦]+")


def _row_level(row: dict[str, Any]) -> int | None:
    """Read an explicit level column; 1-based levels become 0-based."""
    for key in _LEVEL_COLUMN_KEYS:
        if key not in row:
            continue
        value = str(row[key]).strip()
        if re.fullmatch(r"\d+", value):
            return max(0, int(value) - 1)
    return None


def _field_level_and_name(raw_name: Any) -> tuple[int, str]:
    """Infer nesting level from indentation, leading ellipsis or tree glyphs."""
    text = str(raw_name or "").replace("\u3000", " ")
    leading = len(text) - len(text.lstrip(" \t"))
    level = leading // 2
    stripped = text.strip()
    ellipsis = _ELLIPSIS_PREFIX_RE.match(stripped)
    if ellipsis:
        token = ellipsis.group(0)
        remaining = stripped[ellipsis.end():].strip()
        # “……DATA” 是加密业务数据体标记，不是嵌套层级（仅匹配大写字面量）
        if remaining == "DATA":
            stripped = remaining
        else:
            if "…" in token:
                level += max(1, token.count("…"))
            elif len(token) >= 2:
                level += max(1, len(token) // 3)
            stripped = stripped[ellipsis.end():]
    tree = _TREE_PREFIX_RE.match(stripped)
    if tree:
        level += max(1, len(tree.group(0)) // 2)
        stripped = stripped[tree.end():]
    stripped = stripped.lstrip(".:：-–— ").strip()
    return level, stripped


def _build_field_tree(
    entries: list[tuple[int, dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Turn (level, field) rows into nested subFields trees."""
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for level, entry_field in entries:
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            parent = stack[-1][1]
            parent.setdefault("subFields", []).append(entry_field)
            parent_type = parent.setdefault("type", {})
            if parent_type.get("targetType") != "ARRAY":
                parent_type["targetType"] = "OBJECT"
        else:
            roots.append(entry_field)
        stack.append((level, entry_field))
    return roots


_LENGTH_COLUMN_KEYS = (
    "长度",
    "字节数",
    "字节长度",
    "最大长度",
    "最小长度",
    "长度(字节)",
    "length",
)
_PRECISION_COLUMN_KEYS = ("精度", "小数位", "精度,小数位")
_CONDITIONAL_REQUIRED_RE = re.compile(
    r"(?:条件必[填输]|当[^。；;\n]{0,40}?时必[填输]|"
    r"若[^。；;\n]{0,40}?(?:则|就)?必[填输]|"
    r"仅当[^。；;\n]{0,40}?(?:时)?(?:必[填输]|填写))"
)


def _row_type_detail(
    row: dict[str, Any], target_type: str
) -> tuple[int | None, int | None, int | None]:
    """Read an explicit 长度/精度 column; returns (length, precision, scale).

    Rules only: a cell that is not a plain number (or "18,2" for decimals)
    contributes nothing, so no value is invented.
    """
    keys = _PRECISION_COLUMN_KEYS if target_type == "DECIMAL" else _LENGTH_COLUMN_KEYS
    text = ""
    for key in keys + _LENGTH_COLUMN_KEYS:
        value = str(row.get(key) or "").strip()
        if value:
            text = value
            break
    if not text:
        return None, None, None
    compact = re.sub(r"\s+", "", text)
    pair = re.fullmatch(r"(\d{1,4})[,，](\d{1,2})", compact)
    if pair:
        return None, int(pair.group(1)), int(pair.group(2))
    match = re.match(r"(\d{1,6})", compact)
    if not match:
        return None, None, None
    length = int(match.group(1))
    return (length if 1 <= length <= 65535 else None), None, None


def _conditional_required(
    row: dict[str, Any], note: str
) -> str | None:
    """Return the documented conditional-required wording, if any."""
    for text in (str(row.get("是否必须", "")).strip(), note):
        if not text:
            continue
        match = _CONDITIONAL_REQUIRED_RE.search(text)
        if match:
            return match.group(0).strip()[:256]
    return None


def _structured_field(
    row: dict[str, Any],
    dimensions_by_section: dict[str, str],
    evidence: DocumentEvidence,
    transaction_code: str,
    direction: str,
    name_override: str | None = None,
) -> dict[str, Any] | None:
    raw_name = name_override if name_override is not None else str(row.get("字段名称", "")).strip()
    name = re.sub(r"^[.…·]+", "", raw_name).strip()
    if not name:
        return None
    note = str(row.get("备注", "")).strip()
    document_type = str(row.get("数据类型", "")).strip()
    if not document_type:
        document_type = _document_type_from_row(row) or ""
    if not document_type:
        document_type = _sample_document_type(
            evidence, transaction_code, direction, name
        ) or "文档未明确"
    description = (
        str(row.get("中文描述", "")).strip()
        or str(row.get("中文名", "")).strip()
        or note
        or name
    )
    required_text = str(row.get("是否必须", "")).strip().casefold()
    try:
        normalized_type = _document_type(document_type)
    except ValueError:
        normalized_type = {"documentType": document_type}
    length, precision, scale = _row_type_detail(
        row, str(normalized_type.get("targetType") or "")
    )
    if length and "length" not in normalized_type and normalized_type.get(
        "targetType"
    ) in {"STRING", "BINARY"}:
        normalized_type["length"] = length
    if normalized_type.get("targetType") == "DECIMAL":
        if precision and "precision" not in normalized_type:
            normalized_type["precision"] = precision
        if scale is not None and "scale" not in normalized_type:
            normalized_type["scale"] = scale
    field: dict[str, Any] = {
        "name": name,
        "description": description,
        "type": normalized_type,
        "required": required_text
        in {"m", "true", "yes", "y", "是", "必填", "required"},
    }
    required_when = _conditional_required(row, note)
    if required_when:
        field["requiredWhen"] = required_when
    if note:
        field["note"] = note
        format_match = re.search(r"格式\s*[:：]\s*([A-Za-z0-9_.-]+)", note)
        if format_match:
            field["formatHint"] = format_match.group(1)
        reference_match = re.search(
            r"(?:详见|参见|参照|见)\s*(?:表\s*)?(\d+\.\d+)\s*([\u4e00-\u9fffA-Za-z]{2,20})?",
            note,
        ) or re.match(
            r"^\s*(\d+\.\d+)\s*([\u4e00-\u9fffA-Za-z]{2,20})", note
        )
        if reference_match:
            dimension = dimensions_by_section.get(reference_match.group(1))
            if not dimension and reference_match.group(2):
                dimension = dimensions_by_section.get(
                    reference_match.group(2).strip()
                )
            if dimension:
                field["codeDimension"] = dimension
    if normalized_type.get("targetType") not in {"OBJECT", "ARRAY"}:
        enum_values = _parse_enum_values(note)
        if not enum_values and description != note:
            enum_values = _parse_enum_values(description)
        if enum_values:
            field["enumValues"] = enum_values
    return field


_DOCUMENT_TYPE_WORDS = frozenset(
    {
        "char",
        "varchar",
        "string",
        "text",
        "c",
        "an",
        "ans",
        "int",
        "integer",
        "long",
        "short",
        "number",
        "numeric",
        "decimal",
        "bigdecimal",
        "amount",
        "double",
        "float",
        "boolean",
        "bool",
        "date",
        "datetime",
        "time",
        "timestamp",
        "jsonobject",
        "object",
        "array",
        "list",
        "map",
    }
)
_DOCUMENT_TYPE_TOKEN_RE = re.compile(r"([a-z]+)(\(\d+(?:,\d+)?\))?")


def _looks_like_document_type(value: str) -> bool:
    """Report whether a cell value reads as a data type rather than prose."""
    compact = re.sub(r"\s+", "", value).casefold()
    if compact.endswith("型"):
        compact = compact[:-1]
    match = _DOCUMENT_TYPE_TOKEN_RE.fullmatch(compact)
    return bool(match) and match.group(1) in _DOCUMENT_TYPE_WORDS


def _document_type_from_row(row: dict[str, Any]) -> str | None:
    """Recover the data type from extra columns of tables that mislabel it."""
    for key, raw in row.items():
        if key in {"字段名称", "中文描述", "是否必须"}:
            continue
        value = str(raw).strip()
        if value and _looks_like_document_type(value):
            return value
    return None


def _sample_document_type(
    evidence: DocumentEvidence,
    transaction_code: str,
    direction: str,
    field_name: str,
) -> str | None:
    """Infer a missing table type only from the matching outer JSON sample."""
    for sample in evidence.samples:
        if (
            sample.get("interfaceCode") != transaction_code
            or sample.get("direction") != direction
            or sample.get("label") != "JSON 样例"
        ):
            continue
        data = sample.get("data")
        if not isinstance(data, dict):
            continue
        matched = next(
            (
                value
                for key, value in data.items()
                if str(key).casefold() == field_name.casefold()
            ),
            None,
        )
        if isinstance(matched, bool):
            return "Boolean"
        if isinstance(matched, str):
            return "String"
        if isinstance(matched, int):
            return "Integer"
        if isinstance(matched, float):
            return "Decimal"
        if isinstance(matched, dict):
            return "Object"
        if isinstance(matched, list):
            return "Array"
    escaped_name = re.escape(field_name)
    xml_patterns = (
        rf"<\s*{escaped_name}\s*>\s*([^<]*)<\s*/\s*{escaped_name}\s*>",
        rf"<field\s+name=[\"']{escaped_name}[\"']\s*>\s*([^<]*)<\s*/\s*field\s*>",
    )
    for pattern in xml_patterns:
        match = re.search(pattern, evidence.text, re.IGNORECASE)
        if not match:
            continue
        value = match.group(1).strip()
        if re.fullmatch(r"[-+]?\d+", value):
            return "Integer"
        if re.fullmatch(r"[-+]?(?:\d+\.\d+|\d+\.\d*)", value):
            return "Decimal"
        return "String"
    return None


_ENUM_TOKEN_RE = re.compile(
    r"([A-Za-z0-9_.-]{1,32})\s*[-–—:：]\s*(.+?)\s*$"
)
_ENUM_SPLIT_RE = re.compile(
    r"[；;\n]+"
    r"|，(?=\s*[0-9]{1,4}\s*[，,])"
    r"|\s+(?=[0-9]{1,4}\s*[，,])"
    r"|，(?=\s*[A-Za-z0-9_.-]{1,32}\s*[-–—:：])"
)
_ENUM_SPACE_RE = re.compile(r"^([0-9]{1,2})\s+([\u4e00-\u9fff][^，,。;；]{0,60})$")
_ENUM_MEASURE_PREFIXES = (
    "位", "个", "条", "次", "天", "年", "月", "日", "页", "笔", "户", "元", "米", "平方米", "万",
)
#: “00， 表示有记录”这类逗号分隔写法：表格清洗会把单元格换行折成空格，
#: 因此码值和含义之间允许逗号（含全角）或空白。
_ENUM_COMMA_RE = re.compile(
    r"^([0-9]{1,4})\s*[，,、]\s*([\u4e00-\u9fff].{0,59})$"
)


def _strip_enum_filler(meaning: str) -> str:
    """去掉“表示”这类连接词，保留文档枚举含义本身。"""
    return re.sub(r"^表示\s*", "", str(meaning or "").strip()).strip()


def _parse_enum_values(text: str) -> list[dict[str, str]]:
    values: list[dict[str, str]] = []
    for part in _ENUM_SPLIT_RE.split(str(text or "")):
        part = part.strip()
        match = _ENUM_TOKEN_RE.search(part)
        if match:
            code = match.group(1).strip()
            meaning = match.group(2).strip()
        else:
            comma = _ENUM_COMMA_RE.fullmatch(part)
            if comma:
                code = comma.group(1).strip()
                meaning = comma.group(2).strip()
            else:
                spaced = _ENUM_SPACE_RE.fullmatch(part)
                if not spaced:
                    continue
                code = spaced.group(1).strip()
                meaning = spaced.group(2).strip()
                if meaning.startswith(_ENUM_MEASURE_PREFIXES):
                    continue
        meaning = _strip_enum_filler(meaning)
        if not code or not meaning:
            continue
        if re.fullmatch(r"y{2,4}|m{1,2}|d{1,2}|h{1,2}|s{1,2}", code, re.IGNORECASE):
            continue
        if any(value["code"] == code for value in values):
            continue
        values.append({"code": code, "meaning": meaning})
    return values if len(values) >= 2 else []


def _raw_enum_text(
    evidence: DocumentEvidence,
    transaction_code: str,
    direction: str,
    field_name: str,
) -> str:
    for table in evidence.field_tables:
        if table.get("transactionCode") != transaction_code:
            continue
        if str(table.get("direction", "")) + "Fields" != direction:
            continue
        for row in table.get("rows", []):
            names = (
                str(row.get("字段名称", "")),
                str(row.get("字段名称#2", "")),
            )
            if any(
                normalize_for_evidence(name).endswith(
                    normalize_for_evidence(field_name)
                )
                for name in names
                if name
            ):
                return "\n".join(str(value) for value in row.values())
    return ""


def _inline_enum_values(field: dict[str, Any]) -> list[dict[str, str]]:
    """读取字段上已结构化的内联枚举，规则与模型结果都能进入码表。"""
    raw = field.get("enumValues")
    if not isinstance(raw, list):
        return []
    values: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        meaning = str(item.get("meaning") or "").strip()
        if not code or not meaning:
            continue
        if any(value["code"] == code for value in values):
            continue
        values.append({"code": code, "meaning": meaning})
    return values if len(values) >= 2 else []


def _enum_dimension_token(field: dict[str, Any], position: int) -> str:
    """优先用 ASCII 字段名；中文名回退到报文元素名，避免维度退化成下划线。"""
    for key in ("name", "documentName"):
        text = str(field.get(key) or "").strip()
        if re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", text):
            # 驼峰字段名转下划线；全大写的报文元素名（BZ13、SXYXX）保持原样。
            return (
                re.sub(r"(?<!^)(?=[A-Z])", "_", text)
                if re.search(r"[a-z]", text)
                else text
            )
    return f"FIELD_{position + 1}"


def _structured_enum_code_tables(
    field_tables: list[dict[str, Any]],
    evidence: DocumentEvidence,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen_dimensions: set[str] = set()
    seen_code_sets: set[str] = set()
    for table in field_tables:
        transaction_code = str(table.get("transactionCode", "")).strip()
        for direction, role in (
            ("requestFields", "SOURCE"),
            ("responseFields", "TARGET"),
        ):
            def walk(fields: list[dict[str, Any]]) -> None:
                for position, field in enumerate(fields):
                    values = _inline_enum_values(field)
                    if not values:
                        for key in ("note", "description", "formatHint"):
                            values = _parse_enum_values(str(field.get(key, "")))
                            if values:
                                break
                    if not values:
                        values = _parse_enum_values(
                            _raw_enum_text(
                                evidence,
                                transaction_code,
                                direction,
                                field["name"],
                            )
                        )
                    if values and "codeDimension" not in field:
                        token = _enum_dimension_token(field, position)
                        base_dimension = re.sub(
                            r"[^A-Za-z0-9_]", "_", f"{transaction_code}_{token}"
                        ).upper()
                        dimension = base_dimension
                        suffix = 2
                        while dimension in seen_dimensions:
                            dimension = f"{base_dimension}_{suffix}"
                            suffix += 1
                        seen_dimensions.add(dimension)
                        base_code_set_id = re.sub(
                            r"[^A-Za-z0-9_.-]",
                            "_",
                            f"{transaction_code}_{token}",
                        )
                        if base_code_set_id and base_code_set_id[0].isdigit():
                            base_code_set_id = "CODE_" + base_code_set_id
                        code_set_id = base_code_set_id
                        suffix = 2
                        while code_set_id in seen_code_sets:
                            code_set_id = f"{base_code_set_id}_{suffix}"
                            suffix += 1
                        seen_code_sets.add(code_set_id)
                        field["codeDimension"] = dimension
                        result.append(
                            {
                                "codeSetId": code_set_id,
                                "dimensionName": dimension,
                                "dimensionDescription": (
                                    f"{transaction_code} {field['name']} 返回码"
                                ),
                                "codeSetRole": role,
                                "scope": "TRANSACTION",
                                "transactionCodes": [transaction_code],
                                "values": values,
                            }
                        )
                    walk(field.get("subFields") or [])

            walk(table[direction])
    return result


_FIELD_SEMANTICS_ENV = "IR_FIELD_SEMANTICS"
_FIELD_SEMANTICS_KEYS = ("formatHint", "requiredWhen", "enumValues")


def _field_semantics_enabled() -> bool:
    load_project_env()
    value = str(os.getenv(_FIELD_SEMANTICS_ENV, "")).strip().casefold()
    return value not in {"0", "false", "off", "no", "disable"}


def _walk_fields(
    fields: list[Any], path: str
):
    for index, field in enumerate(fields):
        if not isinstance(field, dict):
            continue
        current = f"{path}[{index}]"
        yield current, field
        yield from _walk_fields(field.get("subFields") or [], f"{current}.subFields")


def _field_semantics_candidates(
    field_tables: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Collect fields whose note is not yet fully structured by rules."""
    candidates: list[dict[str, Any]] = []
    for table in field_tables:
        transaction_code = str(table.get("transactionCode") or "")
        for direction in ("requestFields", "responseFields"):
            for path, field in _walk_fields(
                table.get(direction) or [],
                f"{transaction_code}.{direction}",
            ):
                note = str(field.get("note") or "").strip()
                if not note:
                    continue
                if all(key in field for key in _FIELD_SEMANTICS_KEYS):
                    continue
                candidates.append(
                    {
                        "path": path,
                        "name": field.get("name"),
                        "description": field.get("description"),
                        "type": (field.get("type") or {}).get("documentType"),
                        "note": note,
                    }
                )
    return candidates


def _enrich_field_semantics(
    field_tables: list[dict[str, Any]],
    llm_callable: LLMCallable,
) -> dict[str, Any]:
    """Let the model structure natural-language notes; rules always win.

    Only values that appear verbatim in the note are applied, and existing
    rule-derived keys are never overwritten.
    """
    audit: dict[str, Any] = {
        "enabled": True,
        "status": "skipped",
        "candidateCount": 0,
        "appliedCount": 0,
        "reason": "",
    }
    if not _field_semantics_enabled():
        audit["enabled"] = False
        audit["reason"] = "字段备注语义补全已关闭"
        return audit
    candidates = _field_semantics_candidates(field_tables)
    audit["candidateCount"] = len(candidates)
    if not candidates:
        audit["reason"] = "没有待结构化的字段备注"
        return audit
    messages = [
        {
            "role": "system",
            "content": (
                f"[IR_NARROW_TASK:fieldSemantics]\n"
                f"[IR_PROMPT_VERSION:{PROMPT_VERSION}]\n"
                "你是接口文档证据抽取器，不是设计者。只能复制或结构化文档中明确出现的事实。\n"
                "找不到证据时不得补常识、不得编造标识、路径、配置项或默认值。\n"
                "只输出 JSON，不要 Markdown、解释或 <think>。\n"
                f"{TASK_INSTRUCTIONS['fieldSemantics']}\n"
                "输出契约："
                + json.dumps(
                    OUTPUT_CONTRACTS["fieldSemantics"], ensure_ascii=False
                )
            ),
        },
        {
            "role": "user",
            "content": json.dumps({"fields": candidates}, ensure_ascii=False),
        },
    ]
    try:
        response = _as_llm_response(llm_callable(messages))
        payload = _normalize_model_payload("fieldSemantics", response.data)
    except Exception as error:  # 可选增强，失败不影响规则结果
        LOGGER.warning("字段备注语义补全失败，保留规则结果 error=%s", error)
        audit["status"] = "error"
        audit["reason"] = str(error)[:200]
        return audit
    entries = payload.get("fields") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        audit["status"] = "invalid"
        audit["reason"] = response.parse_error or "缺少 fields 列表"
        return audit
    candidates_by_path = {item["path"]: item for item in candidates}
    fields_by_path: dict[str, dict[str, Any]] = {}
    for table in field_tables:
        transaction_code = str(table.get("transactionCode") or "")
        for direction in ("requestFields", "responseFields"):
            for path, field in _walk_fields(
                table.get(direction) or [],
                f"{transaction_code}.{direction}",
            ):
                fields_by_path[path] = field
    applied = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        candidate = candidates_by_path.get(path)
        field = fields_by_path.get(path)
        if candidate is None or field is None:
            continue
        note_text = normalize_for_evidence(candidate["note"])
        for key in _FIELD_SEMANTICS_KEYS:
            if key in field or entry.get(key) in (None, "", []):
                continue
            if key == "enumValues":
                values = entry.get(key)
                if not isinstance(values, list):
                    continue
                grounded = [
                    {"code": str(item["code"]).strip(), "meaning": str(item["meaning"]).strip()}
                    for item in values
                    if isinstance(item, dict)
                    and str(item.get("code") or "").strip()
                    and str(item.get("meaning") or "").strip()
                    and normalize_for_evidence(item["code"]) in note_text
                    and normalize_for_evidence(item["meaning"]) in note_text
                ]
                if len(grounded) >= 2:
                    field[key] = grounded
                    applied += 1
                continue
            value = str(entry.get(key) or "").strip()
            if value and normalize_for_evidence(value) in note_text:
                field[key] = value[:256]
                applied += 1
    audit["status"] = "ok"
    audit["appliedCount"] = applied
    return audit


_FIELD_ERROR_PATH_RE = re.compile(
    r"^\[0]\.(requestFields|responseFields)\[(\d+)]"
)


def _field_error_pendings(
    errors: list[str], transaction_code: str
) -> list[PendingConfirmation]:
    """Turn field-table validation errors into per-field confirmation items."""
    grouped: dict[str, list[str]] = {}
    for error in errors:
        match = _FIELD_ERROR_PATH_RE.match(str(error))
        path = (
            f"$.fieldTables[{transaction_code}]."
            f"{match.group(1)}[{match.group(2)}]"
            if match
            else f"$.fieldTables[{transaction_code}]"
        )
        grouped.setdefault(path, []).append(error)
    return [
        PendingConfirmation(
            path=path,
            task_id=f"fieldTables:{transaction_code}",
            reason="; ".join(items),
            attempts=0,
        )
        for path, items in grouped.items()
    ][:10]


_MAX_RECONCILIATION_ISSUES = 200
_MAX_RECONCILIATION_PENDING = 20


def _reconcile_field_tables(
    field_tables: list[dict[str, Any]],
    code_tables: list[dict[str, Any]],
    evidence: DocumentEvidence,
) -> dict[str, Any]:
    """Cross-check field tables against samples and code tables.

    Three-way reconciliation: documentation table (truth), message sample
    (observed values) and code tables (allowed values). Only deterministic,
    independently verifiable mismatches are reported.
    """
    issues: list[dict[str, Any]] = []
    dimensions = {
        str(table.get("dimensionName") or ""): table
        for table in code_tables
        if isinstance(table, dict) and table.get("dimensionName")
    }
    samples: dict[tuple[str, str], dict[str, Any]] = {}
    for sample in evidence.samples:
        code = str(sample.get("interfaceCode") or "")
        direction = str(sample.get("direction") or "")
        data = sample.get("data")
        if code and direction in {"request", "response"} and isinstance(data, dict):
            samples.setdefault((code, direction), data)
    sampled_names: dict[tuple[str, str], list[str]] = {
        (code, direction): list(names)
        for code, bucket in _structured_sample_fields(evidence).items()
        for direction, names in bucket.items()
    }

    def add(
        code: str,
        direction: str,
        key: str,
        index: int | None,
        field_name: str,
        kind: str,
        severity: str,
        message: str,
    ) -> None:
        if len(issues) >= _MAX_RECONCILIATION_ISSUES:
            return
        path = f"$.fieldTables[{code}].{key}"
        if index is not None:
            path += f"[{index}]"
        issues.append(
            {
                "transactionCode": code,
                "direction": direction,
                "field": field_name,
                "kind": kind,
                "severity": severity,
                "message": message,
                "path": path,
            }
        )

    for table in field_tables:
        code = str(table.get("transactionCode") or "")
        for direction, key in (
            ("request", "requestFields"),
            ("response", "responseFields"),
        ):
            fields = [
                item
                for item in table.get(key) or []
                if isinstance(item, dict)
            ]
            index_by_name = {
                _normalize_field_name(str(field.get("name") or "")): (index, field)
                for index, field in enumerate(fields)
            }
            sample = samples.get((code, direction))
            observed_names = (
                list(sample) if sample else sampled_names.get((code, direction), [])
            )
            if direction == "response":
                # 4.1 公共响应包装（code/message/timestamp/result）归 messageEnvelopes，
                # 不作为单笔交易的字段缺失。
                observed_names = [
                    name
                    for name in observed_names
                    if str(name).casefold() not in _JSON_RESPONSE_ENVELOPE_KEYS
                ]
            if observed_names:
                for name in observed_names:
                    normalized = _normalize_field_name(str(name))
                    if not normalized or normalized in index_by_name:
                        continue
                    add(
                        code,
                        direction,
                        key,
                        None,
                        str(name),
                        "SAMPLE_FIELD_MISSING_IN_TABLE",
                        "MEDIUM",
                        f"样例报文中的字段 {name} 未在字段表定义，可能存在漏字段",
                    )
            for index, field in enumerate(fields):
                name = str(field.get("name") or "")
                dimension = str(field.get("codeDimension") or "")
                if dimension and dimension not in dimensions:
                    add(
                        code,
                        direction,
                        key,
                        index,
                        name,
                        "CODE_DIMENSION_UNRESOLVED",
                        "MEDIUM",
                        f"字段引用的码表维度 {dimension} 在码表中不存在",
                    )
                enum_values = field.get("enumValues")
                if isinstance(enum_values, list) and enum_values and dimension:
                    table_values = dimensions.get(dimension, {}).get("values") or []
                    expected = {
                        str(item.get("code") or "")
                        for item in table_values
                        if isinstance(item, dict)
                    }
                    actual = {
                        str(item.get("code") or "")
                        for item in enum_values
                        if isinstance(item, dict)
                    }
                    if expected and expected != actual:
                        add(
                            code,
                            direction,
                            key,
                            index,
                            name,
                            "ENUM_CODE_TABLE_MISMATCH",
                            "LOW",
                            f"内联枚举与码表 {dimension} 的取值不一致",
                        )
                if not sample:
                    continue
                value = next(
                    (
                        sample[key_name]
                        for key_name in sample
                        if _normalize_field_name(str(key_name))
                        == _normalize_field_name(name)
                    ),
                    None,
                )
                if value is None:
                    continue
                text = str(value)
                if isinstance(enum_values, list) and enum_values:
                    codes = {
                        str(item.get("code") or "")
                        for item in enum_values
                        if isinstance(item, dict)
                    }
                    if codes and text not in codes:
                        add(
                            code,
                            direction,
                            key,
                            index,
                            name,
                            "SAMPLE_VALUE_OUTSIDE_ENUM",
                            "MEDIUM",
                            f"样例值 {text!r} 不在字段枚举取值内",
                        )
                length = (field.get("type") or {}).get("length")
                if (
                    isinstance(length, int)
                    and isinstance(value, str)
                    and len(value) > length
                ):
                    add(
                        code,
                        direction,
                        key,
                        index,
                        name,
                        "SAMPLE_VALUE_TOO_LONG",
                        "MEDIUM",
                        f"样例值长度 {len(value)} 超过字段定义长度 {length}",
                    )
    return {
        "status": "ok",
        "issueCount": len(issues),
        "issues": issues,
    }


_DECLARATION_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_ ]{1,19})\s*[（(]\s*"
    r"([A-Za-z0-9]{1,8})\s*[：:]\s*([^)）]{1,120})[)）]"
)
_DIMENSION_ALIASES = {
    "业务类型": "BUSINESS_TYPE",
    "交易类型": "TRANSACTION_TYPE",
    "查询类型": "QUERY_TYPE",
    "状态": "STATUS",
    "币种": "CURRENCY",
    "证件类型": "ID_TYPE",
}


def _declaration_code_tables(evidence: DocumentEvidence) -> list[dict[str, Any]]:
    """Collect inline ``维度(码值：含义)`` declarations as GLOBAL code tables.

    This is document-agnostic: any Chinese/ASCII dimension label followed by
    ``(code：meaning)`` is grouped, so "业务类型(50：…)" in one document and
    "证件类型(01：…)" in another are handled by the same rule. Unknown labels
    fall back to ``CODE_SET_<n>`` so no document-specific keyword is required.
    """
    grouped: dict[str, list[dict[str, str]]] = {}
    order: list[str] = []
    for match in _DECLARATION_RE.finditer(evidence.text):
        label = match.group(1).strip()
        code = match.group(2).strip()
        meaning = match.group(3).strip()
        if not label or not code or not meaning:
            continue
        if code.isdigit() and len(code) > 4:
            continue
        if label not in grouped:
            grouped[label] = []
            order.append(label)
        if any(item["code"] == code for item in grouped[label]):
            continue
        grouped[label].append({"code": code, "meaning": meaning})
    result: list[dict[str, Any]] = []
    for index, label in enumerate(order, start=1):
        values = grouped[label]
        if len(values) < 2:
            continue
        dimension = _DIMENSION_ALIASES.get(label) or f"CODE_SET_{index}"
        result.append(
            {
                "codeSetId": f"{dimension.lower()}_code_set",
                "dimensionName": dimension,
                "dimensionDescription": f"{label}码表",
                "codeSetRole": "SOURCE",
                "scope": "GLOBAL",
                "transactionCodes": [],
                "values": values,
            }
        )
    return result


def _structured_parent_field(
    row: dict[str, Any], raw_name: str
) -> dict[str, Any] | None:
    """Build the merged parent column of a two-column field table."""
    name = re.sub(r"[（(][^）)]*[）)]", "", raw_name).strip()
    name = re.sub(r"^[.…·]+", "", name).strip()
    if not name:
        return None
    is_array = bool(
        re.search(r"list|\[\s*\]|数组|列表", raw_name, re.IGNORECASE)
    )
    field_type: dict[str, Any] = {
        "documentType": "文档未明确",
        "targetType": "ARRAY" if is_array else "OBJECT",
    }
    if is_array:
        field_type["itemType"] = "OBJECT"
    required_text = str(row.get("是否必须", "")).strip().casefold()
    return {
        "name": name,
        "description": name,
        "type": field_type,
        "required": required_text
        in {"m", "true", "yes", "y", "是", "必填", "required"},
    }


_GROUP_MARKER_KEYWORDS = (
    "多条记录",
    "多条数据",
    "循环记录",
    "循环报文",
    "数组",
    "列表",
    "multiple records",
    "array",
    "list",
)
_GROUP_DIRECTION_VALUES = frozenset(
    {"输入", "输出", "请求", "响应", "应答", "入参", "出参", "request", "response"}
)


def _group_marker(row: dict[str, Any]) -> str | None:
    values = [str(value).strip() for value in row.values() if str(value).strip()]
    if len(values) < 2:
        return None
    lowered = [value.casefold() for value in values]
    keyword_values = [
        value
        for value, text in zip(values, lowered)
        if any(keyword in text for keyword in _GROUP_MARKER_KEYWORDS)
    ]
    if not keyword_values:
        return None
    if len(set(lowered)) == 1:
        return keyword_values[0]
    others = {
        value
        for value, text in zip(values, lowered)
        if value not in _GROUP_DIRECTION_VALUES
    }
    if len(others) == 1:
        return keyword_values[0]
    return None


def _group_field(marker: str, direction: str) -> dict[str, Any]:
    name = "requestRecordList" if direction == "request" else "recordList"
    return {
        "name": name,
        "description": marker,
        "type": {"documentType": "文档未明确", "targetType": "ARRAY"},
        "required": False,
        "note": "文档以分组标记声明多条记录，数组节点名为暂定值，请确认",
        "subFields": [],
    }


def _structured_rows(
    table: dict[str, Any],
    evidence: DocumentEvidence,
    transaction_code: str,
    dimensions_by_section: dict[str, str],
) -> list[dict[str, Any]]:
    parsed: list[tuple[int, dict[str, Any]]] = []
    current_parent: dict[str, Any] | None = None
    group_parent: dict[str, Any] | None = None
    direction = str(table.get("direction", ""))
    for row in table.get("rows", []):
        marker = _group_marker(row)
        if marker:
            group_parent = _group_field(marker, direction)
            parsed.append((0, group_parent))
            current_parent = None
            continue
        parent_raw = str(row.get("字段名称", "")).strip()
        child_raw = str(row.get("字段名称#2", "")).strip()
        if child_raw and parent_raw:
            parent_field = _structured_parent_field(row, parent_raw)
            if parent_field:
                parsed.append((0, parent_field))
                current_parent = parent_field
                child_field = _structured_field(
                    row,
                    dimensions_by_section,
                    evidence,
                    transaction_code,
                    direction,
                    name_override=child_raw,
                )
                if child_field:
                    parent_field.setdefault("subFields", []).append(child_field)
                continue
        if child_raw and current_parent is not None:
            child_field = _structured_field(
                row,
                dimensions_by_section,
                evidence,
                transaction_code,
                direction,
                name_override=child_raw,
            )
            if child_field:
                current_parent.setdefault("subFields", []).append(child_field)
            continue
        if not child_raw:
            current_parent = None
        name_raw = child_raw or parent_raw
        inferred_level, clean_name = _field_level_and_name(name_raw)
        level = _row_level(row)
        if level is None:
            level = inferred_level
        field = _structured_field(
            row,
            dimensions_by_section,
            evidence,
            transaction_code,
            direction,
            name_override=clean_name,
        )
        if field:
            if group_parent is not None:
                group_parent.setdefault("subFields", []).append(field)
            else:
                parsed.append((level, field))
    return _build_field_tree(parsed)


_SAMPLE_DIRECTION_LABEL_RE = re.compile(
    r"^(?:输入|输出|请求|响应|应答)\s*(?:格式|报文|报文体|报文头|内容|参数|体)?$"
)
_XML_FIELD_RE = re.compile(r'<field\s+name="([^"]+)"', re.IGNORECASE)



def _body_fields(block: str) -> list[str]:
    body_match = re.search(r"<body>(.*?)</body>", block, re.IGNORECASE | re.DOTALL)
    if not body_match:
        return []
    names: list[str] = []
    for match in _XML_FIELD_RE.finditer(body_match.group(1)):
        name = match.group(1).strip()
        if name and name not in names:
            names.append(name)
    return names


def _structured_sample_fields(
    evidence: DocumentEvidence,
) -> dict[str, dict[str, list[str]]]:
    """Map XML sample body fields to transaction/direction without guessing types."""
    result: dict[str, dict[str, list[str]]] = {}
    current_code: str | None = None
    current_direction: str | None = None
    block: list[str] | None = None
    for text in evidence.paragraphs:
        stripped = text.strip()
        if not stripped:
            continue
        if block is None and (
            stripped.startswith("<message") or stripped.startswith("<?xml")
        ):
            block = [stripped]
        elif block is not None:
            block.append(stripped)
        if block is not None:
            if "</message>" in stripped:
                names = _body_fields("\n".join(block))
                if current_code and current_direction and names:
                    bucket = result.setdefault(
                        current_code, {"request": [], "response": []}
                    )
                    for name in names:
                        if name not in bucket[current_direction]:
                            bucket[current_direction].append(name)
                block = None
            continue
        heading = _TRANSACTION_HEADING_RE.search(stripped)
        if heading and any(
            keyword in heading.group(1) for keyword in _TRANSACTION_HEADING_KEYWORDS
        ):
            current_code = heading.group(2)
            current_direction = None
            continue
        if _SAMPLE_DIRECTION_LABEL_RE.match(stripped):
            if stripped.startswith(("输入", "请求")):
                current_direction = "request"
            elif stripped.startswith(("输出", "响应", "应答")):
                current_direction = "response"
    return result


def _normalize_field_name(value: str) -> str:
    return str(value).replace("_", "").replace("-", "").casefold()


def _sample_field(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": "从报文样例提取",
        "type": {"documentType": "文档样例", "targetType": "STRING"},
        "required": False,
        "note": "报文样例中的字段，类型待人工确认",
    }


_SAMPLE_LAYOUT_FORMAT_RE = re.compile(
    r"(?i)yy(?:yy)?[-/.]?mm[-/.]?dd(?:\s*hh:?mm:?ss)?"
)
_SAMPLE_LAYOUT_PUNCT_RE = re.compile(
    r"[\s\u3000（）()\[\]【】,，.。、/\\_\-:：;；%％]+"
)
_SAMPLE_LAYOUT_RECORD_CONTAINERS = frozenset(
    {"DETAILS", "RECORDS", "ITEMS", "ROWS", "LIST", "ARRAY", "DATAS"}
)
_SAMPLE_LAYOUT_SKIP_ROOTS = frozenset({"message", "envelope", "soap:envelope"})
_SAMPLE_LAYOUT_MATCH_THRESHOLD = 0.6


def _sample_layout_label(value: Any) -> str:
    """Normalize a Chinese label so sample placeholder text can be matched."""
    text = str(value or "").strip()
    if not text:
        return ""
    text = _SAMPLE_LAYOUT_FORMAT_RE.sub(" ", text)
    text = re.split(r"[：:]", text)[0]
    text = _SAMPLE_LAYOUT_PUNCT_RE.sub("", text)
    return text.casefold()


def _sample_layout_display(value: Any) -> str:
    text = str(value or "").strip()
    text = _SAMPLE_LAYOUT_FORMAT_RE.sub(" ", text)
    return re.split(r"[：:]", text)[0].strip()


def _sample_layout_score(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if left in right or right in left:
        return 0.92
    overlap = len(set(left) & set(right)) / max(len(left), len(right))
    ratio = difflib.SequenceMatcher(None, left, right).ratio()
    return max(overlap, ratio)


def _sample_layout_field_name(tag: str) -> str:
    value = re.sub(r"[^0-9A-Za-z_]+", "_", str(tag or "")).strip("_")
    if not value:
        return "field"
    parts = [part for part in value.split("_") if part]
    if value.isupper() or value.islower():
        name = value.lower()
    else:
        name = parts[0][:1].lower() + parts[0][1:]
        for part in parts[1:]:
            name += part[:1].upper() + part[1:]
    if name[:1].isdigit():
        name = "f" + name
    return name


def _is_sample_record_container(parent_tag: str, child_tags: list[str]) -> bool:
    if not child_tags:
        return False
    parent = str(parent_tag or "").upper()
    singular = str(child_tags[0] or "").upper()
    if parent in _SAMPLE_LAYOUT_RECORD_CONTAINERS:
        return True
    return parent.endswith("S") and bool(singular) and not singular.endswith("S")


def _sample_layout_root(raw_text: Any) -> Any:
    text = str(raw_text or "").strip()
    if not text or "<field " in text.casefold():
        return None
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text).strip()
    if not text:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    if not isinstance(root.tag, str):
        return None
    if root.tag.casefold() in _SAMPLE_LAYOUT_SKIP_ROOTS:
        return None
    return root


def _sample_layout_leaves(
    element: Any,
    path: tuple[str, ...],
    in_record: bool,
    leaves: list[dict[str, Any]],
) -> None:
    children = [child for child in list(element) if isinstance(child.tag, str)]
    if not children:
        leaves.append(
            {
                "tag": str(element.tag),
                "text": str(element.text or "").strip(),
                "path": path,
                "inRecord": in_record,
            }
        )
        return
    record_context = in_record or _is_sample_record_container(
        str(element.tag), [str(child.tag) for child in children]
    )
    for child in children:
        _sample_layout_leaves(
            child, path + (str(element.tag),), record_context, leaves
        )


def _iter_layout_leaf_fields(
    fields: list[dict[str, Any]], *, in_record: bool = False
) -> list[tuple[dict[str, Any], bool]]:
    result: list[tuple[dict[str, Any], bool]] = []
    for item in fields or []:
        if not isinstance(item, dict):
            continue
        type_info = item.get("type")
        sub_fields = item.get("subFields") or []
        is_array = (
            isinstance(type_info, dict)
            and str(type_info.get("targetType") or "").upper() == "ARRAY"
        )
        if sub_fields:
            result.extend(
                _iter_layout_leaf_fields(
                    sub_fields, in_record=in_record or is_array
                )
            )
        else:
            result.append((item, in_record))
    return result


def _match_sample_layout_leaves(
    leaves: list[dict[str, Any]], table_fields: list[dict[str, Any]]
) -> tuple[
    dict[int, dict[str, Any]],
    set[int],
    list[tuple[dict[str, Any], bool]],
]:
    """Greedily match sample leaves to table fields, preferring same record scope."""
    candidates = _iter_layout_leaf_fields(table_fields)
    pairs: list[tuple[float, float, int, int]] = []
    for leaf_index, leaf in enumerate(leaves):
        target = _sample_layout_label(leaf["text"]) or _sample_layout_label(
            leaf["tag"]
        )
        for field_index, (field, in_record) in enumerate(candidates):
            score = _sample_layout_score(
                target, _sample_layout_label(field.get("name"))
            )
            if score < _SAMPLE_LAYOUT_MATCH_THRESHOLD:
                continue
            bonus = 0.15 if bool(leaf["inRecord"]) == in_record else 0.0
            pairs.append((score + bonus, score, leaf_index, field_index))
    pairs.sort(key=lambda item: (-item[0], item[2], item[3]))
    matched: dict[int, dict[str, Any]] = {}
    used_fields: set[int] = set()
    for _total, _score, leaf_index, field_index in pairs:
        if leaf_index in matched or field_index in used_fields:
            continue
        matched[leaf_index] = candidates[field_index][0]
        used_fields.add(field_index)
    return matched, used_fields, candidates


_SAMPLE_LAYOUT_MATCH_PROMPT = (
    "[IR_SAMPLE_FIELD_MATCH]\n"
    "把报文示例字段与字段表行做一对一匹配，判断二者是否描述同一业务字段。"
    "只输出 JSON 对象，结构为 "
    '{"matches":[{"tag":"示例标签","field":"字段表字段名","evidence":"原文依据"}]}，'
    "不得输出解释或其他键。evidence 必须能在该示例字段文本或该字段表行的名称/说明中"
    "逐字找到；没有依据就不要输出该条。含义无关或无法确定时宁可不匹配。"
)


def _sample_match_messages(
    leaves: list[dict[str, Any]],
    candidates: list[tuple[dict[str, Any], bool]],
    leaf_indexes: list[int],
    field_indexes: list[int],
) -> list[dict[str, str]]:
    payload = {
        "sampleLeaves": [
            {"tag": leaves[index]["tag"], "text": leaves[index]["text"]}
            for index in leaf_indexes
        ],
        "tableFields": [
            {
                "name": str(candidates[index][0].get("name") or ""),
                "description": str(candidates[index][0].get("description") or ""),
            }
            for index in field_indexes
        ],
    }
    return [
        {"role": "system", "content": _SAMPLE_LAYOUT_MATCH_PROMPT},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


def _match_evidence_supported(
    evidence: Any,
    leaf: dict[str, Any],
    field: dict[str, Any],
) -> bool:
    quote = normalize_for_evidence(str(evidence or ""))
    if not quote:
        return False
    for source in (
        leaf.get("text"),
        leaf.get("tag"),
        field.get("name"),
        field.get("description"),
        field.get("note"),
    ):
        if quote in normalize_for_evidence(str(source or "")):
            return True
    return False


def _llm_match_sample_layout(
    leaves: list[dict[str, Any]],
    candidates: list[tuple[dict[str, Any], bool]],
    matched_leaves: set[int],
    used_fields: set[int],
    llm_callable: LLMCallable | None,
) -> dict[int, int]:
    """规则匹配不到的残留字段交给模型做一次批量判断，且必须有原文依据。"""
    leaf_indexes = [index for index in range(len(leaves)) if index not in matched_leaves]
    field_indexes = [
        index for index in range(len(candidates)) if index not in used_fields
    ]
    if not leaf_indexes or not field_indexes or llm_callable is None:
        return {}
    try:
        response = _as_llm_response(
            llm_callable(
                _sample_match_messages(
                    leaves, candidates, leaf_indexes, field_indexes
                )
            )
        )
    except Exception as error:  # noqa: BLE001 - 模型不可用时保持规则结果
        LOGGER.warning("报文示例字段匹配调用模型失败: %s", error)
        return {}
    payload = response.data if isinstance(response.data, dict) else {}
    items = payload.get("matches")
    if not isinstance(items, list):
        return {}
    leaf_by_tag = {str(leaves[index]["tag"]): index for index in leaf_indexes}
    field_by_name = {
        str(candidates[index][0].get("name") or ""): index
        for index in field_indexes
    }
    accepted: dict[int, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        leaf_index = leaf_by_tag.get(str(item.get("tag") or ""))
        field_index = field_by_name.get(str(item.get("field") or ""))
        if leaf_index is None or field_index is None:
            continue
        if leaf_index in accepted or field_index in used_fields:
            continue
        if not _match_evidence_supported(
            item.get("evidence"), leaves[leaf_index], candidates[field_index][0]
        ):
            LOGGER.info(
                "报文示例字段匹配缺少原文依据已忽略 tag=%s field=%s",
                item.get("tag"),
                item.get("field"),
            )
            continue
        accepted[leaf_index] = field_index
        used_fields.add(field_index)
        evidence = str(item.get("evidence") or "").strip()
        if evidence:
            leaves[leaf_index]["llmEvidence"] = evidence
    return accepted


def _layout_leaf_field(
    leaf: dict[str, Any],
    order: int,
    matched: dict[str, Any] | None,
) -> dict[str, Any]:
    if matched is not None:
        field = copy.deepcopy(matched)
        field["documentName"] = leaf["tag"]
        field["required"] = bool(field.get("required"))
        field.pop("subFields", None)
        evidence = str(leaf.get("llmEvidence") or "").strip()
        if evidence:
            note = str(field.get("note") or "").strip()
            suffix = f"XML 名按报文示例 {leaf['tag']}（模型匹配依据：{evidence}）"
            field["note"] = f"{note}；{suffix}" if note else suffix
        return field
    display = _sample_layout_display(leaf["text"])
    if not display or re.fullmatch(r"[0-9A-Za-z_.\-]*", display):
        display = ""
    # 示例里已给出中文含义时用它做字段原名（后续翻译成英文 Java 名），
    # XML 元素名仍取示例标签，中文只进描述与 Javadoc。
    name = display if display else _sample_layout_field_name(leaf["tag"])
    return {
        "name": name,
        "documentName": leaf["tag"],
        "description": display or f"示例字段 {leaf['tag']}",
        "type": {"documentType": "报文示例", "targetType": "STRING"},
        "required": False,
        "note": (
            f"报文示例第 {order + 1} 个字段，字段表中未定义；"
            "已按示例补齐，类型与取值待确认"
        ),
    }


def _build_sample_layout_fields(
    element: Any,
    state: dict[str, Any],
) -> dict[str, Any]:
    children = [child for child in list(element) if isinstance(child.tag, str)]
    if not children:
        index = state["cursor"]
        state["cursor"] = index + 1
        leaf = state["leaves"][index]
        return _layout_leaf_field(
            leaf, index, state["matched"].get(index)
        )
    record_container = _is_sample_record_container(
        str(element.tag), [str(child.tag) for child in children]
    )
    sub_fields = [
        _build_sample_layout_fields(child, state)
        for child in children
    ]
    if record_container:
        for child_field in sub_fields:
            child_field["type"] = {
                "documentType": "报文示例",
                "targetType": "ARRAY",
                "itemType": "OBJECT",
            }
    return {
        "name": _sample_layout_field_name(str(element.tag)),
        "documentName": str(element.tag),
        "description": f"报文示例分组 {element.tag}",
        "type": {"documentType": "报文示例", "targetType": "OBJECT"},
        "required": False,
        "subFields": sub_fields,
    }


def _append_layout_fallback_fields(
    fields: list[dict[str, Any]],
    unmatched: list[tuple[dict[str, Any], bool]],
) -> None:
    if not unmatched:
        return
    summary = next(
        (
            item
            for item in fields
            if str(item.get("documentName") or "").casefold() == "summary"
        ),
        None,
    )
    record: dict[str, Any] | None = None
    for item in fields:
        for child in item.get("subFields") or []:
            type_info = child.get("type")
            if (
                isinstance(type_info, dict)
                and str(type_info.get("targetType") or "").upper() == "ARRAY"
            ):
                record = child
                break
        if record is not None:
            break
    for field, in_record in unmatched:
        copy_field = copy.deepcopy(field)
        if not copy_field.get("documentName"):
            copy_field["documentName"] = str(copy_field.get("name") or "")
        note = str(copy_field.get("note") or "").strip()
        reminder = "报文示例未包含该字段，已按字段表补齐"
        copy_field["note"] = f"{note}；{reminder}" if note else reminder
        if in_record and record is not None:
            record.setdefault("subFields", []).append(copy_field)
        elif not in_record and summary is not None:
            summary.setdefault("subFields", []).append(copy_field)
        else:
            fields.append(copy_field)


def _apply_sample_layout(
    evidence: DocumentEvidence,
    field_table: dict[str, Any],
    llm_callable: LLMCallable | None = None,
) -> None:
    """Rebuild DTO fields from the message sample when one is available.

    示例优先：根元素、字段集合、字段顺序、大小写与嵌套结构都以样例为准；
    字段表用于补齐样例缺少的类型信息，样例未出现的字段追加并标注来源。
    """
    transaction_code = str(field_table.get("transactionCode") or "")
    context_heading = str(field_table.get("contextHeading") or "")
    for direction, suffix in (
        ("request", "requestFields"),
        ("response", "responseFields"),
    ):
        sample = next(
            (
                item
                for item in getattr(evidence, "xml_samples", []) or []
                if str(item.get("direction") or "") == direction
                and str(item.get("rawText") or "").strip()
                and (
                    str(item.get("interfaceCode") or "") == transaction_code
                    or (
                        not item.get("interfaceCode")
                        and context_heading
                        and str(item.get("contextHeading") or "") == context_heading
                    )
                )
            ),
            None,
        )
        if not sample:
            continue
        root = _sample_layout_root(sample.get("rawText"))
        if root is None:
            continue
        root_children = {
            str(child.tag).upper() for child in list(root) if isinstance(child.tag, str)
        }
        if {"HEAD", "BODY"} <= root_children or {"HEADER", "BODY"} <= root_children:
            # 报文头/报文体分离的样例由 messageEnvelopes 负责，不在此重排结构。
            continue
        leaves: list[dict[str, Any]] = []
        _sample_layout_leaves(root, (), False, leaves)
        if not leaves:
            continue
        matched, used_fields, candidates = _match_sample_layout_leaves(
            leaves, field_table.get(suffix) or []
        )
        llm_matches = _llm_match_sample_layout(
            leaves,
            candidates,
            set(matched),
            used_fields,
            llm_callable,
        )
        for leaf_index, field_index in llm_matches.items():
            matched[leaf_index] = candidates[field_index][0]
        state = {"leaves": leaves, "matched": matched, "cursor": 0}
        fields = [
            _build_sample_layout_fields(child, state)
            for child in list(root)
            if isinstance(child.tag, str)
        ]
        unmatched = [
            pair
            for index, pair in enumerate(candidates)
            if index not in used_fields
        ]
        _append_layout_fallback_fields(fields, unmatched)
        field_table[suffix] = fields
        field_table[f"{direction}PayloadName"] = str(root.tag)


def _tables_are_continuation(tables: list[dict[str, Any]]) -> bool:
    """True when the grouped tables are consecutive pages of the same section."""
    if len(tables) < 2:
        return False
    heading = tables[0].get("contextHeading")
    indexes = [int(table.get("tableIndex") or -1) for table in tables]
    if any(table.get("contextHeading") != heading for table in tables[1:]):
        return False
    return all(
        indexes[index] == indexes[index - 1] + 1
        for index in range(1, len(indexes))
    )


def _structured_field_tables(
    evidence: DocumentEvidence,
    transaction_codes: list[str],
    dimensions_by_section: dict[str, str],
    llm_callable: LLMCallable | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    sample_fields = _structured_sample_fields(evidence)
    for transaction_code in transaction_codes:
        field_table = {
            "transactionCode": transaction_code,
            "requestFields": [],
            "responseFields": [],
        }
        definition = next(
            (
                item
                for item in evidence.transaction_definitions
                if item.get("transactionCode") == transaction_code
            ),
            None,
        )
        if definition:
            if definition.get("requestPayloadName"):
                field_table["requestPayloadName"] = definition["requestPayloadName"]
            if definition.get("responsePayloadName"):
                field_table["responsePayloadName"] = definition["responsePayloadName"]
        grouped: dict[str, list[dict[str, Any]]] = {
            "requestFields": [],
            "responseFields": [],
        }
        for table in evidence.field_tables:
            if table.get("transactionCode") != transaction_code:
                continue
            direction = str(table.get("direction", "")) + "Fields"
            if direction in grouped:
                grouped[direction].append(table)
        for direction, tables in grouped.items():
            if not tables:
                continue
            roots_by_table = [
                _structured_rows(
                    table, evidence, transaction_code, dimensions_by_section
                )
                for table in tables
            ]
            if len(roots_by_table) > 1:
                base_fields = roots_by_table[0]
                data_field = next(
                    (item for item in base_fields if item.get("name") == "data"),
                    None,
                )
                reference = (
                    " ".join(
                        str(data_field.get(key, ""))
                        for key in ("description", "note")
                    )
                    if data_field
                    else ""
                )
                if data_field and re.search(r"见\s*\d+(?:\.\d+)+", reference):
                    nested = [
                        item
                        for roots in roots_by_table[1:]
                        for item in roots
                    ]
                    if nested:
                        data_field["subFields"] = nested
                        data_field["type"] = {
                            "documentType": "文档未明确",
                            "targetType": "OBJECT",
                        }
                        roots_by_table = roots_by_table[:1]
            if len(roots_by_table) > 1 and _tables_are_continuation(tables):
                # 跨页续表没有自己的分组行，内容应并入上一张表的多条记录分组。
                base_fields = roots_by_table[0]
                groups = [
                    item
                    for item in base_fields
                    if isinstance(item.get("type"), dict)
                    and str(item["type"].get("targetType") or "").upper()
                    == "ARRAY"
                    and item.get("subFields")
                ]
                continuation_has_group = any(
                    isinstance(item.get("type"), dict)
                    and str(item["type"].get("targetType") or "").upper()
                    == "ARRAY"
                    for roots in roots_by_table[1:]
                    for item in roots
                )
                if len(groups) == 1 and not continuation_has_group:
                    groups[0]["subFields"].extend(
                        item for roots in roots_by_table[1:] for item in roots
                    )
                    roots_by_table = roots_by_table[:1]
            for roots in roots_by_table:
                field_table[direction].extend(roots)
        sample = sample_fields.get(transaction_code, {})
        existing = {
            direction: {
                _normalize_field_name(item["name"])
                for item in field_table[direction]
            }
            for direction in ("requestFields", "responseFields")
        }
        for direction, names in sample.items():
            target = direction + "Fields"
            for name in names:
                normalized = _normalize_field_name(name)
                if normalized in existing[target]:
                    continue
                field_table[target].append(_sample_field(name))
                existing[target].add(normalized)
        # 样例为响应、且备注表明由对方返回的字段，不应留在请求表
        response_names = existing["responseFields"]
        field_table["requestFields"] = [
            item
            for item in field_table["requestFields"]
            if _normalize_field_name(item["name"]) not in response_names
            or not any(
                marker in f"{item.get('description', '')}{item.get('note', '')}"
                for marker in (
                    "由对方返回",
                    "对方返回",
                    "系统返回",
                    "系统生产",
                    "结算应用系统",
                )
            )
        ]
        _merge_json_samples(evidence, transaction_code, field_table)
        if field_table["requestFields"] or field_table["responseFields"]:
            _apply_sample_casing(evidence, field_table)
            _apply_sample_layout(evidence, field_table, llm_callable)
            result.append(field_table)
    return result


#: 4.1 公共报文体：响应样例根节点是公共包装，不属于单笔交易字段。
_JSON_RESPONSE_ENVELOPE_KEYS = frozenset({"code", "message", "timestamp", "result"})
_SAMPLE_ONLY_DESCRIPTION = "文档未明确"


def _merge_json_values(left: Any, right: Any) -> Any:
    """Union two parsed JSON samples, preserving the first sample's ordering."""
    if isinstance(left, dict) and isinstance(right, dict):
        merged = dict(left)
        for key, value in right.items():
            merged[key] = (
                _merge_json_values(merged[key], value) if key in merged else value
            )
        return merged
    if isinstance(left, list) and isinstance(right, list):
        if not left:
            return right
        if not right:
            return left
        if isinstance(left[0], dict) and isinstance(right[0], dict):
            merged = list(left)
            for index, item in enumerate(right):
                if index < len(merged):
                    merged[index] = _merge_json_values(merged[index], item)
                else:
                    merged.append(item)
            return merged
        return left
    if left is None:
        return right
    return left


def _json_sample_type(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {"documentType": _SAMPLE_ONLY_DESCRIPTION, "targetType": "OBJECT"}
    if isinstance(value, list):
        return {"documentType": "List", "targetType": "ARRAY"}
    if isinstance(value, bool):
        return {"documentType": _SAMPLE_ONLY_DESCRIPTION, "targetType": "BOOLEAN"}
    if isinstance(value, int):
        return {"documentType": _SAMPLE_ONLY_DESCRIPTION, "targetType": "INTEGER"}
    if isinstance(value, float):
        return {"documentType": _SAMPLE_ONLY_DESCRIPTION, "targetType": "DECIMAL"}
    return {"documentType": "String", "targetType": "STRING"}


def _json_sample_field(name: str, value: Any) -> dict[str, Any]:
    field: dict[str, Any] = {
        "name": name,
        "description": _SAMPLE_ONLY_DESCRIPTION,
        "type": _json_sample_type(value),
        "required": False,
        "source": "SAMPLE_MESSAGE",
    }
    if isinstance(value, dict):
        children = _json_sample_fields(value)
        if children:
            field["subFields"] = children
    elif isinstance(value, list) and value and isinstance(value[0], dict):
        merged_item: dict[str, Any] = {}
        for item in value:
            if isinstance(item, dict):
                merged_item = _merge_json_values(merged_item, item)
        children = _json_sample_fields(merged_item)
        if children:
            field["subFields"] = children
    return field


def _json_sample_fields(value: dict[str, Any]) -> list[dict[str, Any]]:
    return [_json_sample_field(str(name), item) for name, item in value.items()]


def _unwrap_response_sample(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the per-interface ``result`` body and drop the common response wrapper."""
    keys = {str(key).casefold() for key in data}
    if "result" not in keys or "code" not in keys:
        return data
    result = next(
        (value for key, value in data.items() if str(key).casefold() == "result"),
        None,
    )
    if result is None:
        return {}
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        merged_item: dict[str, Any] = {}
        for item in result:
            if isinstance(item, dict):
                merged_item = _merge_json_values(merged_item, item)
        return merged_item
    return {"result": result}


_JSON_ATTRIBUTE_KEYS = (
    "description",
    "type",
    "required",
    "note",
    "requiredWhen",
    "encryptedPayload",
    "codeDimension",
    "formatHint",
    "enumValues",
    "confidence",
)


def _collect_table_fields(
    fields: list[dict[str, Any]], into: dict[str, dict[str, Any]]
) -> None:
    for entry in fields:
        if not isinstance(entry, dict):
            continue
        normalized = _normalize_field_name(str(entry.get("name") or ""))
        if normalized:
            existing = into.get(normalized)
            if existing is None:
                into[normalized] = entry
            elif entry.get("required") and not existing.get("required"):
                # 同一字段出现在多张变体表（如存款/理财）时，任一处必填即必填。
                existing["required"] = True
        _collect_table_fields(entry.get("subFields") or [], into)


def _apply_table_attributes(
    sample_field: dict[str, Any], table_field: dict[str, Any]
) -> None:
    """Copy table attributes onto a sample node; sample keeps structure and casing."""
    sample_type = sample_field.get("type") or {}
    sample_target = str(sample_type.get("targetType") or "").upper()
    for key in _JSON_ATTRIBUTE_KEYS:
        if key not in table_field:
            continue
        if key == "type":
            table_type = table_field.get("type") or {}
            table_target = str(table_type.get("targetType") or "").upper()
            if sample_target in {"OBJECT", "ARRAY"} and table_target not in {
                "OBJECT",
                "ARRAY",
            }:
                continue
            sample_field["type"] = table_type
            continue
        sample_field[key] = table_field[key]


def _deepest_array_container(
    fields: list[dict[str, Any]],
) -> dict[str, Any] | None:
    found: dict[str, Any] | None = None
    for entry in fields:
        children = entry.get("subFields") or []
        if children:
            nested = _deepest_array_container(children)
            if nested is not None:
                found = nested
        target = str((entry.get("type") or {}).get("targetType") or "").upper()
        if target == "ARRAY" and children:
            found = entry
    return found


def _merge_json_samples(
    evidence: DocumentEvidence,
    transaction_code: str,
    field_table: dict[str, Any],
) -> None:
    """Rebuild request/response structure from JSON samples, then add table attributes.

    The sample decides root/nesting/array shape and field order; the field table
    only fills type/required/length/enum by normalized name. Fields present on
    only one side are kept and marked with their provenance.
    """
    payloads: dict[str, list[dict[str, Any]]] = {"request": [], "response": []}
    for sample in evidence.samples:
        if str(sample.get("interfaceCode") or "") != transaction_code:
            continue
        direction = str(sample.get("direction") or "")
        data = sample.get("data")
        if direction not in payloads or not isinstance(data, dict):
            continue
        payloads[direction].append(
            _unwrap_response_sample(data) if direction == "response" else data
        )
    for direction, items in payloads.items():
        if not items:
            continue
        merged: dict[str, Any] = {}
        for item in items:
            merged = _merge_json_values(merged, item)
        sample_fields = _json_sample_fields(merged)
        if not sample_fields:
            continue
        key = f"{direction}Fields"
        table_map: dict[str, dict[str, Any]] = {}
        _collect_table_fields(field_table.get(key) or [], table_map)
        matched: set[str] = set()

        def apply(fields: list[dict[str, Any]]) -> None:
            for entry in fields:
                normalized = _normalize_field_name(str(entry.get("name") or ""))
                table_field = table_map.get(normalized)
                if table_field is not None:
                    _apply_table_attributes(entry, table_field)
                    matched.add(normalized)
                apply(entry.get("subFields") or [])

        apply(sample_fields)
        extras = [
            field
            for normalized, field in table_map.items()
            if normalized not in matched
        ]
        if extras:
            container = _deepest_array_container(sample_fields)
            target = container.get("subFields") if container else sample_fields
            target = target if target is not None else sample_fields
            existing = {
                _normalize_field_name(str(field.get("name") or ""))
                for field in target
            }
            target.extend(
                field
                for field in extras
                if _normalize_field_name(str(field.get("name") or ""))
                not in existing
            )
        field_table[key] = sample_fields


def _sample_spellings(
    evidence: DocumentEvidence, transaction_code: str
) -> tuple[dict[str, str], dict[str, str]]:
    """Return sample element/root spellings keyed by lower-cased name."""
    spellings: dict[str, str] = {}
    roots: dict[str, str] = {}
    for sample in getattr(evidence, "xml_samples", []) or []:
        if str(sample.get("interfaceCode") or "") != transaction_code:
            continue
        root = str(sample.get("root") or "")
        if root:
            roots.setdefault(root.casefold(), root)
        for name in sample.get("elements") or []:
            spellings.setdefault(str(name).casefold(), str(name))
    return spellings, roots


def _apply_sample_spelling(field: dict[str, Any], spellings: dict[str, str]) -> None:
    for key in ("documentName", "name"):
        current = str(field.get(key) or "")
        if not current:
            continue
        spelling = spellings.get(current.casefold())
        if spelling is None:
            continue
        if spelling != current:
            # 示例优先：仅改大小写，不增删字段。
            field["documentName"] = spelling
        break
    for child in field.get("subFields") or []:
        if isinstance(child, dict):
            _apply_sample_spelling(child, spellings)


def _apply_sample_casing(
    evidence: DocumentEvidence, field_table: dict[str, Any]
) -> None:
    """Align annotation names with the message sample when one exists."""
    spellings, roots = _sample_spellings(
        evidence, str(field_table.get("transactionCode") or "")
    )
    if not spellings and not roots:
        return
    for direction in ("requestFields", "responseFields"):
        for field in field_table.get(direction) or []:
            if isinstance(field, dict):
                _apply_sample_spelling(field, spellings)
    for key in ("requestPayloadName", "responsePayloadName"):
        name = str(field_table.get(key) or "")
        if not name:
            continue
        root = roots.get(name.casefold())
        if root and root != name:
            field_table[key] = root


_NUMBERED_HEADING_RE = re.compile(
    r"^\s*[·•▪\-]?\s*(\d+(?:[.．]\d+)+)\s*(.*)$"
)
_DEFINITION_HEADING_RE = re.compile(r"[（(]\s*([A-Za-z][A-Za-z0-9]{2,})\s*[）)]")
_NAMED_INTRO_RE = re.compile(
    r"^\s*[^：:]{0,60}?([A-Za-z][A-Za-z0-9]{2,})\s*[：:]\s*$"
)
_SECTION_REFERENCE_RE = re.compile(
    r"(?:参见|详见|见)\s*(\d+(?:[.．]\d+)+)"
)
_SAMPLE_HEADING_TERMS = ("数据样例", "样例", "示例")
_REQUEST_HEADING_TERMS = ("请求数据", "请求内容")
_RESPONSE_HEADING_TERMS = ("应答数据", "响应数据", "应答内容", "响应内容")


def _heading_matches_section(heading: Any, section: str) -> bool:
    text = str(heading or "")
    return (
        re.match(
            rf"^\s*[·•▪\-]?\s*{re.escape(section)}(?!\d)", text
        )
        is not None
    )


_SECTION_TRANSACTION_HEADING_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z0-9 _\-]{0,40})"
    r"[（(]\s*([A-Za-z][A-Za-z0-9_.-]{2,31}|\d{4,8})\s*[）)]"
)


def _heading_transaction_code(text: str) -> str | None:
    for match in _SECTION_TRANSACTION_HEADING_RE.finditer(text):
        name = match.group(1).strip()
        candidate = match.group(2)
        if not name or candidate.casefold() in _GENERIC_TRANSACTION_TOKENS:
            continue
        if not any(keyword in name for keyword in _TRANSACTION_HEADING_KEYWORDS):
            continue
        return candidate
    return None


def _heading_direction(title: str) -> str | None:
    if any(term in title for term in _SAMPLE_HEADING_TERMS):
        return "sample"
    if any(term in title for term in _REQUEST_HEADING_TERMS):
        return "request"
    if any(term in title for term in _RESPONSE_HEADING_TERMS):
        return "response"
    return None


def _fields_for_heading(
    evidence: DocumentEvidence,
    section: str,
    transaction_code: str,
    dimensions_by_section: dict[str, str],
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for table in evidence.field_tables:
        if not _heading_matches_section(table.get("contextHeading"), section):
            continue
        for field in _structured_rows(
            table, evidence, transaction_code, dimensions_by_section
        ):
            normalized = _normalize_field_name(str(field.get("name") or ""))
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            fields.append(field)
    return fields


def _generic_definition_groups(paragraphs: list[str]) -> set[str]:
    """Return parent sections that hold shared payload definitions.

    A heading such as "5.6.2 一般性请求数据（ReqCodeInfo）" marks its parent
    section (5.6) as a definition container, so a sibling block such as
    "5.6.4 对账请求数据（ReqCheck）" is a shared payload as well even though its
    own title carries no generic wording. Only headings with at least two
    levels contribute, so a chapter-level "示例" never marks every trade.
    """
    groups: set[str] = set()
    for paragraph in paragraphs:
        heading = _NUMBERED_HEADING_RE.match(str(paragraph).strip())
        if not heading:
            continue
        section = heading.group(1).replace("．", ".")
        if section.count(".") < 2:
            continue
        if any(
            marker in heading.group(2) for marker in GENERIC_DEFINITION_MARKERS
        ):
            groups.add(section.rsplit(".", 1)[0])
    return groups


def _shared_payload_definitions(
    evidence: DocumentEvidence,
    dimensions_by_section: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """Collect named payload blocks such as ReqCodeInfo/ResultInfo.

    A numbered heading that names an identifier in parentheses and owns field
    tables defines a reusable payload block, not a business transaction.
    """
    definitions: dict[str, dict[str, Any]] = {}
    generic_groups = _generic_definition_groups(evidence.paragraphs)
    for paragraph in evidence.paragraphs:
        heading = _NUMBERED_HEADING_RE.match(paragraph.strip())
        if not heading:
            continue
        section = heading.group(1).replace("．", ".")
        named = _DEFINITION_HEADING_RE.search(heading.group(2))
        if not named:
            continue
        identifier = named.group(1)
        if identifier.casefold() in _GENERIC_TRANSACTION_TOKENS:
            continue
        fields = _fields_for_heading(
            evidence, section, identifier, dimensions_by_section
        )
        if fields:
            definitions[identifier] = {
                "section": section,
                "fields": fields,
                "generic": section.rsplit(".", 1)[0] in generic_groups
                or any(
                    marker in heading.group(2)
                    for marker in GENERIC_DEFINITION_MARKERS
                ),
            }
    return definitions


def _section_references(
    evidence: DocumentEvidence,
    definitions: dict[str, dict[str, Any]],
    dimensions_by_section: dict[str, str],
) -> tuple[
    list[tuple[str, str, str]],
    dict[tuple[str, str, str], list[dict[str, Any]]],
]:
    """Resolve ``参见 5.6.3`` and ``... ReqCodeInfo：`` inside request/response sections.

    A section that carries its own field table wins over the shared definition:
    documents often restate a shared payload with fewer fields (for example a
    request that only needs ReqCode and Operator).
    """
    section_to_identifier = {
        meta["section"]: identifier for identifier, meta in definitions.items()
    }
    references: list[tuple[str, str, str]] = []
    named_blocks: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    seen: set[tuple[str, str, str]] = set()
    current_code: str | None = None
    current_section = ""
    current_direction: str | None = None
    for paragraph in evidence.paragraphs:
        text = paragraph.strip()
        if not text:
            continue
        heading = _NUMBERED_HEADING_RE.match(text)
        if heading:
            current_section = heading.group(1).replace("．", ".")
            code = _heading_transaction_code(text)
            direction = _heading_direction(heading.group(2))
            if code:
                current_code = code
                current_direction = None
            elif direction:
                current_direction = direction
            else:
                current_direction = None
            continue
        if current_code is None or current_direction not in {"request", "response"}:
            continue
        targets: list[str] = []
        for match in _SECTION_REFERENCE_RE.finditer(text):
            identifier = section_to_identifier.get(
                match.group(1).replace("．", ".")
            )
            if identifier:
                targets.append(identifier)
        intro = _NAMED_INTRO_RE.match(text)
        if intro:
            identifier = intro.group(1)
            fields = _fields_for_heading(
                evidence, current_section, identifier, dimensions_by_section
            )
            if fields:
                named_blocks.setdefault(
                    (current_code, current_direction, identifier), fields
                )
            targets.append(identifier)
        for target in targets:
            key = (current_code, current_direction, target)
            if key in seen:
                continue
            seen.add(key)
            references.append(key)
    return references, named_blocks


def _shared_definition_codes(
    definitions: dict[str, dict[str, Any]],
    references: list[tuple[str, str, str]],
) -> set[str]:
    """Referenced named blocks (and their sibling blocks) are not transactions.

    Blocks under a generic definition section are shared payloads even when no
    prose references them, because such sections describe common data packets
    rather than one business transaction.
    """
    shared = {
        identifier
        for identifier, meta in definitions.items()
        if meta.get("generic")
    }
    referenced = {
        target for _, _, target in references if target in definitions
    }
    if not referenced:
        return shared
    parents = {
        definitions[target]["section"].rsplit(".", 1)[0]
        for target in referenced
    }
    shared |= {
        identifier
        for identifier, meta in definitions.items()
        if identifier in referenced
        or meta["section"].rsplit(".", 1)[0] in parents
    }
    return shared


def _merge_field_metadata(
    target: dict[str, Any], extra: dict[str, Any]
) -> None:
    """Fill missing annotation metadata and merge nested definitions by name."""
    for key in ("note", "requiredWhen", "formatHint", "codeDimension", "enumValues"):
        if key not in target and extra.get(key) not in (None, "", []):
            target[key] = copy.deepcopy(extra[key])
    extra_children = extra.get("subFields")
    if not isinstance(extra_children, list) or not extra_children:
        return
    target_children = target.get("subFields")
    if not isinstance(target_children, list):
        target["subFields"] = copy.deepcopy(extra_children)
        target_type = target.get("type") or {}
        if target_type.get("targetType") not in {"OBJECT", "ARRAY"}:
            target["type"] = {
                "documentType": target_type.get("documentType") or "文档未明确",
                "targetType": "OBJECT",
            }
        return
    by_name = {
        _normalize_field_name(str(child.get("name") or "")): child
        for child in target_children
        if isinstance(child, dict)
    }
    for child in extra_children:
        if not isinstance(child, dict):
            continue
        key = _normalize_field_name(str(child.get("name") or ""))
        if not key:
            continue
        if key in by_name:
            _merge_field_metadata(by_name[key], child)
            continue
        target_children.append(copy.deepcopy(child))
        by_name[key] = target_children[-1]


def _dedupe_fields(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge repeated field names inside one direction, keeping the first."""
    by_name: dict[str, dict[str, Any]] = {}
    result: list[dict[str, Any]] = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        key = _normalize_field_name(str(field.get("name") or ""))
        if not key:
            continue
        if key in by_name:
            _merge_field_metadata(by_name[key], field)
            continue
        by_name[key] = field
        result.append(field)
    return result


def _apply_reference_fields(
    field_tables_by_code: dict[str, dict[str, Any]],
    references: list[tuple[str, str, str]],
    definitions: dict[str, dict[str, Any]],
    named_blocks: dict[tuple[str, str, str], list[dict[str, Any]]],
) -> None:
    for transaction_code, direction, identifier in references:
        target_fields = named_blocks.get((transaction_code, direction, identifier))
        if not target_fields:
            meta = definitions.get(identifier)
            target_fields = meta["fields"] if meta else None
        if not target_fields:
            continue
        field_table = field_tables_by_code.get(transaction_code)
        if field_table is None:
            field_table = {
                "transactionCode": transaction_code,
                "requestFields": [],
                "responseFields": [],
            }
            field_tables_by_code[transaction_code] = field_table
        key = f"{direction}Fields"
        existing = {
            _normalize_field_name(str(field.get("name") or "")): field
            for field in field_table[key]
            if isinstance(field, dict)
        }
        for field in target_fields:
            normalized = _normalize_field_name(str(field.get("name") or ""))
            if not normalized:
                continue
            if normalized in existing:
                _merge_field_metadata(existing[normalized], field)
                continue
            field_table[key].append(copy.deepcopy(field))
            existing[normalized] = field_table[key][-1]
    for field_table in field_tables_by_code.values():
        for key in ("requestFields", "responseFields"):
            field_table[key] = _dedupe_fields(field_table[key])


_HEX_CIPHERTEXT_RE = re.compile(
    r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])"
)

_SESSION_KEY_LENGTH_RE = re.compile(
    r"(?:lengthBytes|会话密钥(?:长度|字节数)?)\s*(?:[=:：]|为)?\s*(\d{1,2})(?!\d)",
    re.IGNORECASE,
)

_ENVELOPE_ID = "COMMON_MESSAGE_ENVELOPE"
_DEFAULT_ENVELOPE_WRAPPER = {
    "rootElement": "message",
    "headElement": "head",
    "bodyElement": "body",
    "fieldElement": "field",
    "listElement": "field-list",
    "nameAttribute": "name",
}
_ENVELOPE_ROOT_RE = re.compile(
    r"<!ELEMENT\s+([A-Za-z_][\w.-]*)\s*\(\s*([A-Za-z_][\w.-]*)\s*,\s*"
    r"([A-Za-z_][\w.-]*)\s*\)"
)
_ENVELOPE_FIELD_RE = re.compile(
    r"<!ELEMENT\s+([A-Za-z_][\w.-]*)\s+\(#PCDATA\)"
)
_JAVA_SIMPLE_NAME_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def _java_simple_name(value: str) -> str:
    """Keep a document field name when it is already a legal Java identifier."""
    text = str(value or "").strip()
    if _JAVA_SIMPLE_NAME_RE.fullmatch(text):
        return text
    words = [item for item in re.split(r"[^A-Za-z0-9]+", text) if item]
    if not words:
        return ""
    head, *tail = words
    result = head[:1].lower() + head[1:] + "".join(
        word[:1].upper() + word[1:] for word in tail
    )
    if not re.match(r"^[A-Za-z_$]", result):
        result = f"f{result}"
    return result


def _envelope_wrapper(evidence: DocumentEvidence) -> dict[str, str]:
    """Read the XML wrapper element names from the document's DTD/sample."""
    wrapper = dict(_DEFAULT_ENVELOPE_WRAPPER)
    text = evidence.text
    root = _ENVELOPE_ROOT_RE.search(text)
    if root and root.group(2) != root.group(3):
        wrapper["rootElement"] = root.group(1)
        wrapper["headElement"] = root.group(2)
        wrapper["bodyElement"] = root.group(3)
    field = _ENVELOPE_FIELD_RE.search(text)
    if field:
        wrapper["fieldElement"] = field.group(1)
    list_match = re.search(
        rf"<\s*({re.escape(wrapper['fieldElement'])}[-\w]*list)\s+name\s*=",
        text,
    )
    if list_match:
        wrapper["listElement"] = list_match.group(1)
    return wrapper


def _envelope_head_fields(
    evidence: DocumentEvidence,
    direction: str,
    dimensions_by_section: dict[str, str],
) -> list[dict[str, Any]]:
    """Collect the shared message-head fields of one direction."""
    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for table in evidence.field_tables:
        if table.get("messageSection") != "HEAD":
            continue
        if str(table.get("direction") or "") != direction:
            continue
        for row in table.get("rows") or []:
            field = _structured_field(
                row, dimensions_by_section, evidence, "", direction
            )
            if field is None:
                continue
            name = _java_simple_name(field["name"])
            if not name or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            field["name"] = name
            fields.append(field)
    return fields


def _structured_message_envelopes(
    evidence: DocumentEvidence,
    transaction_codes: list[str],
    dimensions_by_section: dict[str, str],
) -> list[dict[str, Any]]:
    """Build the optional message envelope group from the shared head tables."""
    request_fields = _envelope_head_fields(
        evidence, "request", dimensions_by_section
    )
    response_fields = _envelope_head_fields(
        evidence, "response", dimensions_by_section
    )
    if not request_fields and not response_fields:
        return []
    if not transaction_codes:
        return []
    message_format = "XML" if "xml" in evidence.text.casefold() else "JSON"
    return [
        {
            "envelopeId": _ENVELOPE_ID,
            "messageFormat": message_format,
            "appliesToTransactionCodes": list(transaction_codes),
            "wrapper": _envelope_wrapper(evidence),
            "requestHeadFields": request_fields,
            "responseHeadFields": response_fields,
        }
    ]


def _document_ciphertext_encoding(evidence: DocumentEvidence) -> str | None:
    text = evidence.text.casefold()
    if "base64" in text:
        return "BASE64"
    if _HEX_CIPHERTEXT_RE.search(evidence.text):
        return "HEX"
    return None


def _document_session_key_length(
    evidence: DocumentEvidence, token: str
) -> int | dict[str, str]:
    """会话密钥长度：文档写明就用真实值，否则留部署占位符。

    schema 的 ``SessionKeyPolicy`` 要求 ``perMessage`` 与 ``lengthBytes`` 同时存在，
    缺失会让结构化策略校验失败并产生无谓 pending。
    """
    match = _SESSION_KEY_LENGTH_RE.search(evidence.text)
    if match:
        length = int(match.group(1))
        if 16 <= length <= 64:
            return length
    return _deployment_placeholder(f"TBD_{token}_SESSION_KEY_LENGTH")


def _deployment_placeholder(reference_name: str) -> dict[str, str]:
    return {
        "referenceType": "DEPLOYMENT_PLACEHOLDER",
        "referenceName": reference_name,
    }


#: schema 要求 ``^TBD_[A-Z0-9][A-Z0-9_]{2,123}$``，token 上限留出后缀空间。
_PLACEHOLDER_TOKEN_MAX = 96


def _placeholder_tokens(transaction_codes: list[str]) -> list[str]:
    """把交易码映射为合法的占位符 token，并保证同一批次内不撞名。

    交易码可能含 ``.``、``-`` 等非 ``[A-Z0-9_]`` 字符（如 ``4.1``），必须折叠为
    下划线，否则 ``TBD_4.1_CRYPTO_ENABLED`` 不满足 schema。折叠会带来新的撞名
    （``4.1`` 与 ``4-1`` 都变成 ``4_1``），因此重复项追加数字后缀。
    """
    tokens: list[str] = []
    used: set[str] = set()
    for code in transaction_codes:
        base = re.sub(r"[^A-Z0-9_]", "_", str(code).upper())
        base = re.sub(r"_+", "_", base).strip("_")
        base = base[:_PLACEHOLDER_TOKEN_MAX].strip("_")
        if not base:
            base = "TRANSACTION"
        token = base
        suffix = 2
        while token in used:
            token = f"{base}_{suffix}"
            suffix += 1
        used.add(token)
        tokens.append(token)
    return tokens


def _none_cryptography(transaction_codes: list[str]) -> dict[str, Any]:
    if not transaction_codes:
        return {}
    policies = [
        {
            "transactionCode": code,
            "schemeId": "NONE",
            "enabledReference": _deployment_placeholder(
                f"TBD_{token}_CRYPTO_ENABLED"
            ),
            "algorithms": {
                "keyTransport": "NONE",
                "payloadCipher": "NONE",
                "mode": "NONE",
                "signature": "NONE",
            },
            "ciphertextEncoding": "NONE",
            "keyReferences": [],
        }
        for code, token in zip(
            transaction_codes, _placeholder_tokens(transaction_codes)
        )
    ]
    return {
        "globalSwitchReference": _deployment_placeholder(
            "TBD_GLOBAL_CRYPTO_ENABLED"
        ),
        "policies": policies,
    }


def _structured_cryptography(
    evidence: DocumentEvidence, transaction_codes: list[str]
) -> dict[str, Any]:
    """Derive crypto policies from document evidence, scheme-agnostically.

    - SM2 + SM4 evidence -> ENVELOPE_SM2_SM4 (per-message session key).
    - SM4 only -> STATIC_SM4_ECB with a STATIC_SYMMETRIC_KEY reference.
    - Other combinations are left unset so the confirmation step can fill them.

    No document-specific key or transaction code is hardcoded; ciphertext
    encoding is detected from a HEX/BASE64 clue in the text.
    """
    text = evidence.text.casefold()
    has_sm4 = "sm4" in text
    has_sm2 = "sm2" in text
    if not has_sm4:
        return _none_cryptography(transaction_codes)
    mode = (
        "ECB"
        if "ecb" in text
        else "CBC"
        if "cbc" in text
        else "GCM"
        if "gcm" in text
        else "ECB"
    )
    envelope = has_sm2
    if not envelope and mode != "ECB":
        return _none_cryptography(transaction_codes)
    encoding = _document_ciphertext_encoding(evidence)
    policies: list[dict[str, Any]] = []
    for transaction_code, token in zip(
        transaction_codes, _placeholder_tokens(transaction_codes)
    ):
        if envelope:
            policy: dict[str, Any] = {
                "transactionCode": transaction_code,
                "schemeId": "ENVELOPE_SM2_SM4",
                "algorithms": {
                    "keyTransport": "SM2",
                    "payloadCipher": "SM4",
                    "mode": mode,
                    "signature": "NONE",
                },
                "keyReferences": [
                    {
                        "purpose": "PEER_PUBLIC_KEY",
                        "reference": _deployment_placeholder(
                            f"TBD_{token}_PEER_PUBLIC_KEY"
                        ),
                    },
                    {
                        "purpose": "SELF_PRIVATE_KEY",
                        "reference": _deployment_placeholder(
                            f"TBD_{token}_SELF_PRIVATE_KEY"
                        ),
                    },
                ],
            }
            # ENVELOPE_SM2_SM4 语义上就是每报文临时会话密钥，schema 也强制要求该字段。
            policy["sessionKey"] = {
                "perMessage": True,
                "lengthBytes": _document_session_key_length(evidence, token),
            }
        else:
            policy = {
                "transactionCode": transaction_code,
                "schemeId": "STATIC_SM4_ECB",
                "algorithms": {
                    "keyTransport": "NONE",
                    "payloadCipher": "SM4",
                    "mode": "ECB",
                    "signature": "NONE",
                },
                "keyReferences": [
                    {
                        "purpose": "STATIC_SYMMETRIC_KEY",
                        "reference": _deployment_placeholder(
                            f"TBD_{token}_STATIC_SM4_KEY"
                        ),
                    }
                ],
            }
        policy["ciphertextEncoding"] = (
            encoding
            if encoding
            else _deployment_placeholder(
                f"TBD_{token}_CIPHERTEXT_ENCODING"
            )
        )
        policy["enabledReference"] = _deployment_placeholder(
            f"TBD_{token}_CRYPTO_ENABLED"
        )
        policies.append(policy)
    return {
        "globalSwitchReference": _deployment_placeholder(
            "TBD_GLOBAL_CRYPTO_ENABLED"
        ),
        "policies": policies,
    }


_ENCRYPTED_PAYLOAD_MARKERS = ("加密", "密文", "加解密", "ciphertext", "encrypt")


def _mark_encrypted_payloads(
    field_tables: list[dict[str, Any]], cryptography: dict[str, Any]
) -> list[dict[str, Any]]:
    """Mark the envelope field that travels as ciphertext.

    A trade with a non-NONE crypto policy carries one payload field whose
    documented value is an encrypted string. Mark it so DTO generation uses
    ``String`` while the decrypted plaintext model keeps its subFields. The
    rule is structural, not name-based: prefer a field whose note mentions
    encryption/ciphertext, otherwise the only OBJECT field in that direction.
    """
    encrypted_codes = {
        str(policy.get("transactionCode"))
        for policy in (cryptography.get("policies") or [])
        if isinstance(policy, dict)
        and str(policy.get("schemeId") or "NONE").upper() != "NONE"
    }
    if not encrypted_codes:
        return field_tables
    for table in field_tables:
        if str(table.get("transactionCode")) not in encrypted_codes:
            continue
        for direction in ("requestFields", "responseFields"):
            fields = [
                field
                for field in table.get(direction) or []
                if isinstance(field, dict)
            ]
            object_fields = [
                field
                for field in fields
                if str((field.get("type") or {}).get("targetType") or "").upper()
                == "OBJECT"
            ]
            for field in fields:
                if field.get("encryptedPayload"):
                    continue
                target = str(
                    (field.get("type") or {}).get("targetType") or ""
                ).upper()
                text = (
                    f"{field.get('description', '')}{field.get('note', '')}"
                    f"{field.get('formatHint', '')}"
                ).casefold()
                mentioned = any(
                    marker.casefold() in text
                    for marker in _ENCRYPTED_PAYLOAD_MARKERS
                )
                if target in {"OBJECT", "STRING"} and mentioned:
                    field["encryptedPayload"] = True
                elif target == "OBJECT" and len(object_fields) == 1:
                    field["encryptedPayload"] = True
    return field_tables


_FRAME_NAME_ALIASES = ("字段名称", "字段名", "元素名", "名称")
_FRAME_BYTES_ALIASES = ("字节数", "字节长度", "字节大小", "字节")
_FRAME_DESCRIPTION_ALIASES = ("中文描述", "字段描述", "描述", "字段说明", "备注", "说明")
_FRAME_UNBOUNDED_RE = re.compile(r"无限制|不限|不固定|变长|variable", re.IGNORECASE)
_FRAME_DIGITS_RE = re.compile(r"\d+")
_FRAME_QUOTED_CONSTANT_RE = re.compile(r"[“\"']([^”\"']{1,8})[”\"']")
_FRAME_MESSAGE_TYPE_RE = re.compile(r"PKT_[A-Z_]+[（(]\s*(\d{3,8})\s*[）)]")
_FRAME_TIMEOUT_RE = re.compile(r"T\s*=\s*(\d{1,3})\s*秒", re.IGNORECASE)


def _frame_cell(row: dict[str, str], aliases: tuple[str, ...]) -> str:
    for key, value in row.items():
        normalized = re.sub(r"[\s:：()（）\[\]【】_-]+", "", str(key)).casefold()
        if any(alias.casefold() in normalized for alias in aliases):
            return str(value or "").strip()
    return ""


def _frame_length_bytes(cell: str) -> int:
    if not cell or _FRAME_UNBOUNDED_RE.search(cell):
        return 0
    match = _FRAME_DIGITS_RE.search(cell)
    return int(match.group(0)) if match else 0


def _frame_role(name: str, description: str, length_bytes: int) -> str:
    compact = re.sub(r"\s+", "", f"{name}{description}").casefold()
    if length_bytes == 0:
        return "PAYLOAD"
    if "endsign" in compact or "结束标记" in compact:
        return "TRAILER"
    if compact.startswith("messagetype") or "消息类型" in compact:
        return "MESSAGE_TYPE"
    if compact.startswith("packetsize") or (
        "数据包" in compact and ("大小" in compact or "长度" in compact)
    ):
        return "PAYLOAD_LENGTH"
    if compact.startswith("datasize") or (
        "消息体" in compact and ("大小" in compact or "长度" in compact)
    ):
        return "MESSAGE_LENGTH"
    if "msgid" in compact or ("消息" in compact and "流水" in compact):
        return "SEQUENCE"
    if compact.startswith("cmd") or "命令字" in compact or "命令或响应" in compact:
        return "TRANSACTION_CODE"
    if "rescode" in compact or "返回代码" in compact or "响应码" in compact:
        return "RESULT_CODE"
    if "银行标识" in compact or "bankcode" in compact or "bankid" in compact:
        return "BANK_ID"
    if "编码方式" in compact or "字符集" in compact:
        return "ENCODING"
    if "保留" in compact or "reserved" in compact:
        return "RESERVED"
    return "OTHER"


def _frame_constant(role: str, description: str, document_text: str) -> str | None:
    if role == "MESSAGE_TYPE":
        match = _FRAME_MESSAGE_TYPE_RE.search(document_text)
        return match.group(1) if match else None
    if role == "TRAILER":
        match = _FRAME_QUOTED_CONSTANT_RE.search(description)
        return match.group(1) if match else None
    if role == "RESERVED" and "置空格" not in description:
        match = re.search(r"置\s*([0-9A-Za-z])", description)
        return match.group(1) if match else None
    return None


def _frame_padding(role: str, description: str) -> str:
    if "右补空格" in description:
        return "RIGHT"
    if "左补空格" in description or "置空格" in description:
        return "LEFT" if "左补空格" in description else "RIGHT"
    if role in {
        "MESSAGE_TYPE",
        "SEQUENCE",
        "PAYLOAD_LENGTH",
        "MESSAGE_LENGTH",
        "TRANSACTION_CODE",
        "RESULT_CODE",
        "ENCODING",
    }:
        return "LEFT"
    return "NONE"


def _structured_socket_binding(evidence: DocumentEvidence) -> dict[str, Any] | None:
    """Build an ordered fixed-frame layout from 字节数 tables.

    A document that defines a byte-level frame lists every segment with a byte
    width (消息类型/消息头/消息体/消息尾). The tables carry no transaction code,
    so they never become field tables; they are the framing contract instead.
    """
    tables = [
        table
        for table in evidence.field_tables
        if table.get("frameSection")
    ]
    if not tables:
        return None
    tables.sort(key=lambda item: int(item.get("tableIndex") or 0))
    fields: list[dict[str, Any]] = []
    for table in tables:
        for row in table.get("rows") or []:
            if not isinstance(row, dict):
                continue
            name = _frame_cell(row, _FRAME_NAME_ALIASES)
            if not name:
                continue
            description = _frame_cell(row, _FRAME_DESCRIPTION_ALIASES)[:1000]
            length_bytes = _frame_length_bytes(_frame_cell(row, _FRAME_BYTES_ALIASES))
            role = _frame_role(name, description, length_bytes)
            field: dict[str, Any] = {
                "name": name,
                "lengthBytes": length_bytes,
                "role": role,
            }
            constant = _frame_constant(role, description, evidence.text)
            if constant is not None:
                field["constant"] = constant
            padding = _frame_padding(role, description)
            if padding != "NONE" or role == "PAYLOAD":
                field["padding"] = padding
            field["encoding"] = "ASCII"
            if description:
                field["description"] = description
            fields.append(field)
    roles = {field["role"] for field in fields}
    if "PAYLOAD" not in roles or "TRANSACTION_CODE" not in roles:
        return None
    payload_index = next(
        index for index, field in enumerate(fields) if field["role"] == "PAYLOAD"
    )
    payload_length = next(
        (field for field in fields if field["role"] == "PAYLOAD_LENGTH"), None
    )
    if payload_length is None:
        return None
    message_length = next(
        (field for field in fields if field["role"] == "MESSAGE_LENGTH"), None
    )
    binding: dict[str, Any] = {
        "framing": "BINARY_FRAME",
        "transactionCodeField": next(
            field["name"] for field in fields if field["role"] == "TRANSACTION_CODE"
        ),
        "headerBytes": sum(
            field["lengthBytes"] for field in fields[:payload_index]
        ),
        "trailerBytes": sum(
            field["lengthBytes"] for field in fields[payload_index + 1 :]
        ),
        "payloadLengthField": payload_length["name"],
        "frameFields": fields,
    }
    if message_length is not None:
        binding["messageLengthField"] = message_length["name"]
    text = evidence.text
    if "短连接" in text:
        binding["connectionMode"] = "SHORT"
    elif "长连接" in text:
        binding["connectionMode"] = "LONG"
    timeout = _FRAME_TIMEOUT_RE.search(text)
    if timeout:
        binding["timeoutSeconds"] = int(timeout.group(1))
    return binding


_GBK_DEFAULT_RE = re.compile(
    r"gbk[^\n。；;，,]{0,4}[，,]?\s*(?:默认|缺省)|(?:默认|缺省)[^\n。；;]{0,6}gbk",
    re.IGNORECASE,
)


def _structured_character_encoding(text: str) -> str | None:
    """Prefer the encoding the document declares as its default.

    Protocols that carry an ASCII/GBK header often mention UTF-8 only as an
    optional per-message switch ("编码方式为 GBK，默认置空或 0；UTF-8 则设为 1"),
    so a bare mention of UTF-8 must not override the declared default.
    """
    if _GBK_DEFAULT_RE.search(text):
        return "GBK"
    folded = text.casefold()
    if "utf-8" in folded or "utf8" in folded:
        return "UTF-8"
    if "gbk" in folded:
        return "GBK"
    return None


def _structured_communications(
    evidence: DocumentEvidence, transaction_codes: list[str]
) -> list[dict[str, Any]]:
    text = evidence.text.casefold()
    entry_type = _structured_entry_type(evidence)
    message_format = "JSON" if "json" in text else "XML" if "xml" in text else None
    character_encoding = _structured_character_encoding(evidence.text)
    socket_binding = (
        _structured_socket_binding(evidence) if entry_type == "SOCKET" else None
    )
    communications: list[dict[str, Any]] = []
    for transaction_code in transaction_codes:
        identifier = str(transaction_code)
        if not re.match(r"^[A-Za-z_]", identifier):
            identifier = f"TX_{identifier}"
        communication: dict[str, Any] = {
            "communicationId": f"{identifier}_COMMUNICATION",
            "transactionCodes": [transaction_code],
        }
        if entry_type:
            communication["entryType"] = entry_type
        resolved_message_format = message_format or "JSON"
        communication["messageFormat"] = resolved_message_format
        communication["characterEncoding"] = character_encoding or "UTF-8"
        communication["routingStrategy"] = (
            "METHOD_LEVEL" if entry_type == "HTTP" else "TRANSACTION_CODE"
        )
        if entry_type == "HTTP":
            communication["http"] = {
                "method": "POST",
                "contentType": (
                    "application/xml"
                    if resolved_message_format == "XML"
                    else "application/json"
                ),
            }
        elif socket_binding is not None:
            communication["socket"] = copy.deepcopy(socket_binding)
        communications.append(communication)
    return communications


def _evidence_contains(evidence: DocumentEvidence, value: Any) -> bool:
    needle = normalize_for_evidence(value)
    return bool(needle) and needle in normalize_for_evidence(evidence.text)


def _ground_transactions(value: list[dict[str, Any]], evidence: DocumentEvidence) -> list[str]:
    errors: list[str] = []
    for index, item in enumerate(value):
        for key in ("transactionCode", "transactionName", "entryType"):
            if not _evidence_contains(evidence, item[key]):
                errors.append(f"transactions[{index}].{key} 在文档中找不到证据")
    return errors


_CRYPTO_EXPLANATION_CODES = frozenset(
    {"ECB", "CBC", "GCM", "SM2", "SM3", "SM4", "AES", "RSA", "BASE64", "HEX"}
)
_CRYPTO_EXPLANATION_NAME_MARKERS = (
    "加解密",
    "加密算法",
    "解密算法",
    "分组模式",
    "数字信封",
    "对称加密",
    "非对称加密",
    "密钥协商",
)
_URL_IN_PARAGRAPH_RE = re.compile(r"https?://[^\s，。；;、<>\"']+")
#: 文档常用“endpointPath：/api/xx”这类裸路径声明端点，不含协议头。
_ENDPOINT_DECLARATION_RE = re.compile(
    r"(?:endpointPath|接口地址|请求地址|服务地址|端点地址|endpoint|url)"
    r"\s*[:：=]\s*[`\"'“”]?([^\s`\"'“”，。；;、<>]+)",
    re.IGNORECASE,
)


def _drop_crypto_explanation_transactions(
    transactions: list[dict[str, Any]], evidence: DocumentEvidence
) -> list[dict[str, Any]]:
    """Drop algorithm-description paragraphs that the model promoted to trades.

    A section such as "接口采用 SM4（ECB）…" is not an interface contract. Only
    drop when the code looks like an algorithm name, the name reads like an
    encryption explanation, and there is no field table or sample evidence.
    """
    field_codes = {
        str(table.get("transactionCode") or "").upper()
        for table in evidence.field_tables
    }
    sample_codes = {
        str(sample.get("interfaceCode") or "").upper()
        for sample in evidence.samples
    }
    kept: list[dict[str, Any]] = []
    for item in transactions:
        if not isinstance(item, dict):
            continue
        code = str(item.get("transactionCode") or "").strip().upper()
        name = str(item.get("transactionName") or "")
        promoted_algorithm = code in _CRYPTO_EXPLANATION_CODES or bool(
            re.fullmatch(r"(?:SM|AES|RSA)\d*", code)
        )
        if (
            promoted_algorithm
            and any(marker in name for marker in _CRYPTO_EXPLANATION_NAME_MARKERS)
            and code not in field_codes
            and code not in sample_codes
        ):
            LOGGER.warning(
                "剔除加密算法描述被误识别为交易 transactionCode=%s transactionName=%s",
                item.get("transactionCode"),
                name,
            )
            continue
        kept.append(item)
    return kept


def _document_http_endpoints(evidence: DocumentEvidence) -> list[str]:
    endpoints: list[str] = []
    seen: set[str] = set()

    def remember(path: str) -> None:
        if not path or path == "/" or path in seen:
            return
        seen.add(path)
        endpoints.append(path)

    for paragraph in evidence.paragraphs:
        for match in _URL_IN_PARAGRAPH_RE.finditer(str(paragraph)):
            url = match.group(0).rstrip("）)]}，。；;、")
            remember(urlparse(url).path)
        for match in _ENDPOINT_DECLARATION_RE.finditer(str(paragraph)):
            value = match.group(1).rstrip("）)]}，。；;、")
            remember(
                urlparse(value).path if "://" in value else value
            )
    return endpoints


def _match_document_endpoint(paths: list[str], transaction_code: str) -> str:
    code = transaction_code.casefold()
    for path in paths:
        if path.casefold().endswith("/" + code):
            return path
    for path in paths:
        if code in path.casefold():
            return path
    return ""


def _backfill_http_endpoints(
    communications: list[dict[str, Any]],
    evidence: DocumentEvidence,
    derived: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Fill missing ``http.endpointPath`` from document URLs or interface semantics.

    The confirmation form used to fall back to ``/{transactionCode}`` even
    when the document declared ``http://ip:port/cbirc/...``; backfilling here
    keeps the document path in the IR before anyone edits the form. 文档没有
    给出任何接口地址时，按交易名称翻译成有语义的英文路径并把来源记为
    ``DERIVED_SEMANTIC``，避免端点缺失把整组通讯证据判成不完整。
    """
    paths = _document_http_endpoints(evidence)
    # 语义路径可能与文档地址或其它接口撞车，撞车时用章节标识后缀区分。
    used_paths = {path.casefold() for path in paths}
    for item in communications:
        if not isinstance(item, dict):
            continue
        if str(item.get("entryType") or "").upper() != "HTTP":
            continue
        http = item.get("http")
        if not isinstance(http, dict):
            http = {}
        if str(http.get("endpointPath") or "").strip():
            continue
        codes = [str(code) for code in item.get("transactionCodes") or [] if code]
        matches = [
            endpoint
            for endpoint in (_match_document_endpoint(paths, code) for code in codes)
            if endpoint
        ]
        updated = dict(http)
        if len(codes) != 1:
            continue
        code = codes[0]
        if len(matches) == 1:
            updated["endpointPath"] = matches[0]
        elif code.upper().startswith("SECTION_") or not paths:
            # 按接口兜底：混合文档里只有缺失 URL 的接口退回章节标识（SECTION_*），
            # 这里单独给它补语义路径，不能因为其它接口声明了地址就放弃推导。
            endpoint = semantic_endpoint_path(_transaction_name(evidence, code), code)
            if endpoint.casefold() in used_paths:
                endpoint = f"{endpoint.rstrip('/')}-{code.lower().replace('_', '-')}"
            used_paths.add(endpoint.casefold())
            updated["endpointPath"] = endpoint
            if derived is not None:
                derived.append({"transactionCode": code, "endpointPath": endpoint})
            LOGGER.info(
                "端点路径按接口语义推导（DERIVED_SEMANTIC）：%s → %s", code, endpoint
            )
        elif len(paths) == 1:
            # 文档只声明了一个端点时，唯一交易直接采用它，避免退化成猜测路径。
            updated["endpointPath"] = paths[0]
        else:
            continue
        updated.setdefault("method", "POST")
        item["http"] = updated
    return communications


def _ground_nested_fields(
    item: dict[str, Any], path: str, evidence: DocumentEvidence
) -> list[str]:
    """Ground subFields against the same document rows, recursively."""
    errors: list[str] = []
    for index, child in enumerate(item.get("subFields") or []):
        child_path = f"{path}.subFields[{index}]"
        for value in (
            child["name"],
            child["description"],
            child["type"]["documentType"],
            child.get("note"),
            child.get("codeDimension"),
            child.get("formatHint"),
        ):
            if value in {"文档未明确", "未明确"}:
                continue
            if value and not _evidence_contains(evidence, value):
                errors.append(f"{child_path} 的值 {value!r} 在文档中找不到证据")
        matched_rows: list[str] = []
        for table in evidence.field_tables:
            for row in table.get("rows", []):
                row_names = (
                    str(row.get("字段名称", "")),
                    str(row.get("字段名称#2", "")),
                )
                if any(
                    normalize_for_evidence(name).endswith(
                        normalize_for_evidence(child["name"])
                    )
                    for name in row_names
                    if name
                ):
                    matched_rows.append(
                        " | ".join(str(part) for part in row.values())
                    )
        if not matched_rows:
            errors.append(f"{child_path} 无法关联到文档字段行")
        else:
            row_text = normalize_for_evidence(" ".join(matched_rows))
            for associated in (
                child["name"],
                child["description"],
                child["type"]["documentType"],
            ):
                if (
                    associated not in {"文档未明确", "未明确"}
                    and row_text
                    and normalize_for_evidence(associated) not in row_text
                ):
                    errors.append(
                        f"{child_path} 的字段事实未出现在同一文档行: {associated!r}"
                    )
        errors.extend(_ground_nested_fields(child, child_path, evidence))
    return errors


_COVERAGE_NAME_KEYS = (
    "字段名称",
    "字段名称#2",
    "参数名",
    "数据内容",
    "数据项",
    "节点属性",
)
_COVERAGE_SKIP_NAMES = {
    "字段名称",
    "参数名",
    "节点",
    "数据内容",
    "项目",
    "方向",
    "备注",
    "说明",
}
_COVERAGE_GROUP_HINTS = ("多条记录", "以下记录", "以下数据项")
_COVERAGE_DATA_TYPE_RE = re.compile(
    r"^(?:char|varchar|string|text|number|numeric|decimal|int|integer|long|"
    r"bool|boolean|date|datetime|timestamp|object|array|list|binary|bytes)"
    r"\s*(?:\([^)]*\))?$",
    re.IGNORECASE,
)


def _coverage_row_name(row: Any) -> tuple[str, str] | None:
    """Return ``(normalized, display)`` for one evidence row, skipping wrappers."""
    if not isinstance(row, dict):
        return None
    for key in _COVERAGE_NAME_KEYS:
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        if raw in _COVERAGE_SKIP_NAMES or raw.casefold() in _COVERAGE_SKIP_NAMES:
            return None
        if any(hint in raw for hint in _COVERAGE_GROUP_HINTS):
            return None
        if _COVERAGE_DATA_TYPE_RE.match(raw):
            return None
        normalized = normalize_for_evidence(raw)
        if normalized:
            return normalized, raw
        return None
    return None


def _coverage_section_label(table: dict[str, Any]) -> str:
    for key in ("contextHeading", "title"):
        value = str(table.get(key) or "").strip()
        if value:
            return value
    return str(
        table.get("messageSection") or table.get("frameSection") or ""
    ).strip()


def _coverage_row_direction(rows: list[Any]) -> str | None:
    for row in rows:
        if not isinstance(row, dict):
            continue
        value = " ".join(
            str(row.get(key) or "") for key in ("项目", "方向", "报文方向")
        ).casefold()
        if any(term in value for term in ("输入", "请求", "request")):
            return "request"
        if any(term in value for term in ("输出", "响应", "应答", "response")):
            return "response"
    return None


def _coverage_name_map(rows: list[Any]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        name = _coverage_row_name(row)
        if name is None:
            continue
        normalized, display = name
        result.setdefault(normalized, {"name": display, "description": ""})
    return result


def _payload_field_map(fields: Any) -> dict[str, dict[str, Any]]:
    """Collect recursive field attributes keyed by normalized name."""
    result: dict[str, dict[str, Any]] = {}
    for field in fields or []:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or "").strip()
        normalized = normalize_for_evidence(name)
        if normalized:
            result.setdefault(
                normalized,
                {
                    "name": name,
                    "description": str(field.get("description") or ""),
                    "group": bool(field.get("subFields") or field.get("children")),
                },
            )
        for child_key in ("subFields", "children"):
            for key, info in _payload_field_map(field.get(child_key)).items():
                result.setdefault(key, info)
    return result


def _coverage_matches(mapping: dict[str, Any], target: str) -> bool:
    """Exact, containment or description match against a normalized name."""
    if not target:
        return False
    if target in mapping:
        return True
    for normalized, info in mapping.items():
        if not normalized or not isinstance(info, dict):
            continue
        if _coverage_alias(normalized, target):
            return True
        description = normalize_for_evidence(info.get("description"))
        if description and _coverage_alias(description, target):
            return True
    return False


def _coverage_subsequence(short: str, long: str) -> bool:
    iterator = iter(long)
    return all(character in iterator for character in short)


def _coverage_alias(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if len(left) < 2 or len(right) < 2:
        return False
    if left in right or right in left:
        return True
    if len(left) >= 3 and len(right) >= 3:
        # 错误码 / 错误代码, 错误描述 / 错误代码描述 keep the same characters
        # in order even though the table and XML sample spell them differently.
        return _coverage_subsequence(left, right) or _coverage_subsequence(
            right, left
        )
    return False


_XML_ELEMENT_RE = re.compile(
    r"<([A-Za-z_][\w.\-]*)[^>]*>([^<>]*)</\1>"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _xml_element_texts(raw: str) -> list[tuple[str, str]]:
    """Return ``(tag, text)`` for leaf elements that carry Chinese labels."""
    result: list[tuple[str, str]] = []
    for match in _XML_ELEMENT_RE.finditer(str(raw or "")):
        tag = match.group(1)
        text = re.sub(r"\s+", " ", match.group(2)).strip()
        if not text or "<" in text or ">" in text:
            continue
        if not _CJK_RE.search(text):
            continue
        text = re.sub(r"^[^：:]{1,12}[：:]\s*", "", text)
        if not _CJK_RE.search(text):
            continue
        result.append((tag, text))
    return result


def _xml_coverage_errors(
    xml_samples: list[dict[str, Any]],
    code: str,
    expected: dict[str, dict[str, str]],
    actual: dict[str, dict[str, Any]],
) -> list[str]:
    errors: list[str] = []
    for sample in xml_samples:
        label = str(sample.get("contextHeading") or code)
        limit = 0
        for tag, text in _xml_element_texts(sample.get("rawText") or ""):
            normalized = normalize_for_evidence(text)
            if not normalized:
                continue
            if _coverage_matches(expected, normalized) or _coverage_matches(
                actual, normalized
            ):
                continue
            errors.append(
                f"章节 {label} 的 XML 示例元素 <{tag}> 文本 {text!r} 未出现在字段表中"
            )
            limit += 1
            if limit >= 5:
                break
    return errors


def _field_table_coverage_errors(
    value: dict[str, Any], evidence: DocumentEvidence
) -> list[str]:
    """Compare extracted fields with the document's per-section field sets.

    Counting the lower bound cannot catch a table that carries the right number
    of fields from the wrong section. This gate groups evidence by
    ``(transactionCode, direction, section heading)`` and checks the field sets
    themselves, so missing fields, section mix-ups and cross-transaction
    swallowing are reported with the section and field names.
    """
    if not isinstance(value, dict):
        return []
    code = str(value.get("transactionCode") or "")
    if not code:
        return []
    errors: list[str] = []

    section_sets: dict[tuple[str, str, str], dict[str, dict[str, str]]] = {}
    for table in evidence.field_tables:
        table_code = str(table.get("transactionCode") or "")
        if not table_code:
            continue
        direction = str(table.get("direction") or "")
        rows = table.get("rows") or []
        if direction not in {"request", "response"}:
            direction = _coverage_row_direction(rows) or ""
        if not direction:
            continue
        names = _coverage_name_map(rows)
        if not names:
            continue
        label = _coverage_section_label(table) or table_code
        section_sets.setdefault((table_code, direction, label), {}).update(names)

    code_sections = {
        key: names for key, names in section_sets.items() if key[0] == code
    }
    expected_by_direction: dict[str, dict[str, dict[str, str]]] = {
        "request": {},
        "response": {},
    }
    labels_by_direction: dict[str, list[str]] = {"request": [], "response": []}
    for (_table_code, direction, label), names in code_sections.items():
        expected_by_direction[direction].update(names)
        if label not in labels_by_direction[direction]:
            labels_by_direction[direction].append(label)

    actual_by_direction = {
        "request": _payload_field_map(value.get("requestFields")),
        "response": _payload_field_map(value.get("responseFields")),
    }
    has_evidence = {key[1] for key in code_sections}
    for direction in ("request", "response"):
        if direction not in has_evidence:
            continue
        expected = expected_by_direction[direction]
        actual = actual_by_direction[direction]
        labels = labels_by_direction[direction]
        section_label = "；".join(labels) if labels else code
        direction_label = "请求" if direction == "request" else "应答"
        if not value.get(f"{direction}Fields"):
            errors.append(
                f"章节 {section_label} 存在{direction_label}字段表，"
                f"但 {direction}Fields 为空"
            )
            continue
        missing = [
            info["name"]
            for normalized, info in expected.items()
            if not _coverage_matches(actual, normalized)
        ]
        extra = [
            info
            for normalized, info in actual.items()
            if not info.get("group") and not _coverage_matches(expected, normalized)
        ]
        if missing:
            errors.append(
                f"章节 {section_label} 的{direction_label}字段缺失："
                f"{'、'.join(missing)}"
            )
        if not extra:
            continue
        foreign: list[str] = []
        for info in extra:
            normalized = normalize_for_evidence(info["name"])
            owner = next(
                (
                    (other_code, label)
                    for (other_code, other_direction, label), names in section_sets.items()
                    if not (other_code == code and label in labels)
                    and other_direction == direction
                    and _coverage_matches(names, normalized)
                ),
                None,
            )
            if owner:
                foreign.append(
                    f"{info['name']}（章节 {owner[1]}，交易码 {owner[0]}）"
                )
            else:
                foreign.append(str(info["name"]))
        errors.append(
            f"章节 {section_label} 的{direction_label}字段不属于该章节："
            f"{'；'.join(foreign)}"
        )
        actual_names = {
            normalized
            for normalized, info in actual.items()
            if not info.get("group")
        }
        wrong_section = next(
            (
                (other_code, label)
                for (other_code, other_direction, label), names in section_sets.items()
                if not (other_code == code and label in labels)
                and other_direction == direction
                and other_code != code
                and len(names) == len(actual_names)
                and all(
                    _coverage_matches(names, name) for name in actual_names
                )
            ),
            None,
        )
        if wrong_section is not None:
            errors.append(
                f"章节 {section_label} 的{direction_label}字段数量一致但字段集合不匹配，"
                f"疑似章节归属错误：当前字段实际属于章节 {wrong_section[1]}"
                f"（交易码 {wrong_section[0]}）"
            )

    xml_samples = [
        sample
        for sample in evidence.xml_samples
        if str(sample.get("interfaceCode") or "") == code
    ]
    if xml_samples:
        expected_all: dict[str, dict[str, str]] = {}
        for names in code_sections.values():
            expected_all.update(names)
        actual_all: dict[str, dict[str, Any]] = {}
        for direction in ("request", "response"):
            actual_all.update(actual_by_direction[direction])
        if not actual_all and not expected_all:
            errors.append("文档存在 XML 报文示例，但字段表为空")
        else:
            errors.extend(
                _xml_coverage_errors(
                    xml_samples,
                    code,
                    expected_all,
                    actual_all,
                )
            )
    return errors


def _ground_field_table(value: dict[str, Any], evidence: DocumentEvidence) -> list[str]:
    errors: list[str] = []
    if not _evidence_contains(evidence, value["transactionCode"]):
        errors.append("fieldTable.transactionCode 在文档中找不到证据")
    for direction in ("requestFields", "responseFields"):
        for index, item in enumerate(value[direction]):
            evidence_values = [
                item["name"],
                item["description"],
                item["type"]["documentType"],
                item.get("note"),
                item.get("codeDimension"),
                item.get("formatHint"),
            ]
            for field_value in evidence_values:
                if field_value in {"文档未明确", "未明确"}:
                    continue
                if field_value and not _evidence_contains(evidence, field_value):
                    errors.append(
                        f"{direction}[{index}] 的值 {field_value!r} 在文档中找不到证据"
                    )
            source_tables = [
                table
                for table in evidence.field_tables
                if table.get("transactionCode") == value["transactionCode"]
                and f"{table.get('direction') or ''}Fields" == direction
            ]
            if not source_tables:
                # 文档没有按交易码/方向标注字段表时，退化为同一交易或全部字段表取证。
                source_tables = [
                    table
                    for table in evidence.field_tables
                    if table.get("transactionCode") == value["transactionCode"]
                ] or list(evidence.field_tables)
            has_required_column = any(
                "是否必须" in table.get("headers", []) for table in source_tables
            )
            source_rows: list[str] = []
            matched_tables: list[dict[str, Any]] = []
            source_required: bool | None = None
            for source_table in source_tables:
                for row in source_table.get("rows", []):
                    source_name = re.sub(
                        r"[（(][^）)]*[）)]",
                        "",
                        str(row.get("字段名称", "")),
                    ).strip()
                    if normalize_for_evidence(source_name).endswith(
                        normalize_for_evidence(item["name"])
                    ):
                        source_rows.append(" | ".join(str(part) for part in row.values()))
                        if not any(known is source_table for known in matched_tables):
                            matched_tables.append(source_table)
                        required_text = str(row.get("是否必须", "")).strip().casefold()
                        source_required = required_text in {
                            "m",
                            "true",
                            "yes",
                            "y",
                            "是",
                            "必填",
                            "required",
                        }
            if source_rows:
                # 分页会把同一字段的类型说明拆到下一张表，取证时合并整张表文本。
                source_rows.extend(
                    " | ".join(
                        str(part)
                        for row in table.get("rows", [])
                        for part in row.values()
                    )
                    for table in matched_tables
                )
            if not source_rows:
                source_rows = [
                    paragraph
                    for paragraph in evidence.paragraphs
                    if normalize_for_evidence(item["name"])
                    in normalize_for_evidence(paragraph)
                ]
                if source_rows:
                    normalized_rows = [normalize_for_evidence(row) for row in source_rows]
                    has_true = any("true" in row or "必填" in row for row in normalized_rows)
                    has_false = any("false" in row or "非必填" in row for row in normalized_rows)
                    if has_true != has_false:
                        source_required = has_true
            if not source_rows:
                for source_table in evidence.tables:
                    for raw_row in source_table.get("rows", []):
                        row = (
                            " | ".join(str(part) for part in raw_row.values())
                            if isinstance(raw_row, dict)
                            else " | ".join(str(part) for part in raw_row)
                        )
                        if normalize_for_evidence(item["name"]) not in normalize_for_evidence(row):
                            continue
                        source_rows.append(row)
                        normalized_row = normalize_for_evidence(row)
                        has_true = any(
                            marker in normalized_row
                            for marker in ("true", "必填", "必须", "required")
                        )
                        has_false = any(
                            marker in normalized_row
                            for marker in ("false", "非必填", "可选", "optional")
                        )
                        if has_true != has_false:
                            source_required = has_true
            row_text = normalize_for_evidence(" ".join(source_rows))
            for associated in (
                item["name"],
                item["description"],
                item["type"]["documentType"],
            ):
                if row_text and normalize_for_evidence(associated) not in row_text:
                    errors.append(
                        f"{direction}[{index}] 的字段事实未出现在同一文档行: {associated!r}"
                    )
            if not row_text:
                errors.append(f"{direction}[{index}] 无法关联到文档字段行")
            elif source_required is None:
                if has_required_column:
                    errors.append(
                        f"{direction}[{index}].required 缺少可关联的文档证据"
                    )
            elif source_required != item["required"]:
                errors.append(
                    f"{direction}[{index}].required 与文档字段行不一致"
                )
            errors.extend(
                _ground_nested_fields(item, f"{direction}[{index}]", evidence)
            )
    return errors


def _ground_code_tables(value: list[dict[str, Any]], evidence: DocumentEvidence) -> list[str]:
    errors: list[str] = []
    normalized_text = normalize_for_evidence(evidence.text)
    ignored = {"SOURCE", "TARGET", "GLOBAL", "TRANSACTION"}
    for table_index, table in enumerate(value):
        candidates = [

            table["dimensionDescription"],
            *table["transactionCodes"],
        ]
        for item in table["values"]:
            candidates.extend((item["code"], item["meaning"]))
        for item in candidates:
            if item in ignored:
                continue
            needle = normalize_for_evidence(item)
            if needle and needle not in normalized_text:
                errors.append(
                    f"codeTables[{table_index}] 的值 {item!r} 在文档中找不到证据"
                )
    return errors


def _ground_recursive(
    value: Any,
    evidence: DocumentEvidence,
    path: str,
    ignored: set[str],
) -> list[str]:
    errors: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            errors.extend(_ground_recursive(item, evidence, f"{path}.{key}", ignored))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            errors.extend(_ground_recursive(item, evidence, f"{path}[{index}]", ignored))
    elif isinstance(value, str) and value not in ignored and not _evidence_contains(evidence, value):
        errors.append(f"{path} 的值 {value!r} 在文档中找不到证据")
    return errors


def _ground_crypto(value: dict[str, Any], evidence: DocumentEvidence) -> list[str]:
    ignored = {
        "CONFIG_ITEM",
        "ENV_VAR",
        "KEY_ALIAS",
        "ENVIRONMENT_VARIABLE",
        "SECRET_ALIAS",
        "PEER_PUBLIC_KEY",
        "SELF_PRIVATE_KEY",
        "STATIC_SYMMETRIC_KEY",
        "NONE",
        "BASE64",
        "HEX",
    }
    return _ground_recursive(value, evidence, "cryptography", ignored)


def _ground_communications(value: list[dict[str, Any]], evidence: DocumentEvidence) -> list[str]:
    ignored = {
        "HTTP",
        "SOCKET",
        "JSON",
        "XML",
        "UTF-8",
        "GBK",
        "METHOD_LEVEL",
        "TRANSACTION_CODE",
        "DIRECT_MANAGER",
        "POST",
        "application/json",
        "application/xml",
        "text/xml",
        "text/plain",
        "LENGTH_PREFIXED",
        "DELIMITER_TERMINATED",
        "FIXED_LENGTH",
        "BINARY_FRAME",
        "MESSAGE_TYPE",
        "SEQUENCE",
        "RESERVED",
        "PAYLOAD_LENGTH",
        "MESSAGE_LENGTH",
        "RESULT_CODE",
        "BANK_ID",
        "ENCODING",
        "PAYLOAD",
        "TRAILER",
        "OTHER",
        "ASCII",
        "LEFT",
        "RIGHT",
        "NONE",
        "SHORT",
        "LONG",
    }
    return _ground_recursive(value, evidence, "communications", ignored)


class NarrowTaskRunner:
    def __init__(
        self,
        evidence: DocumentEvidence,
        llm_callable: LLMCallable,
        *,
        max_attempts: int = 3,
        schema_path: Path = DEFAULT_SCHEMA,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts 必须大于等于 1")
        self.evidence = evidence
        self.llm_callable = llm_callable
        self.max_attempts = max_attempts
        self.schema_path = schema_path
        self.traces: list[TaskTrace] = []

    def _messages(
        self,
        task_id: str,
        evidence_payload: dict[str, Any],
        previous_errors: list[str],
    ) -> list[dict[str, str]]:
        base_task_id = task_id.split(":", 1)[0]
        system = f"""[IR_NARROW_TASK:{task_id}]
[IR_PROMPT_VERSION:{PROMPT_VERSION}]
你是接口文档证据抽取器，不是设计者。只能复制或结构化文档中明确出现的事实。
找不到证据时不得补常识、不得编造标识、路径、配置项或默认值。
只输出 JSON，不要 Markdown、解释或 <think>。
如果证据里确实没有本组内容，返回 {SKIPPED_RESULT_CONTRACT}，不要为了满足结构编造。
{TASK_INSTRUCTIONS[base_task_id]}
输出契约：{json.dumps(OUTPUT_CONTRACTS[base_task_id], ensure_ascii=False)}"""
        user: dict[str, Any] = {"evidence": evidence_payload}
        if previous_errors:
            user["previousValidationErrors"] = previous_errors
            user["retryInstruction"] = (
                "只修正这些校验错误；没有证据的值不要编造。"
                "如果错误是格式或契约问题，严格按输出契约返回 JSON；"
                "如果文档确实缺少本组证据，返回"
                f"{SKIPPED_RESULT_CONTRACT}，不要勉强填字段。"
            )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
        ]

    def run(
        self,
        task_id: str,
        expected_key: str,
        evidence_payload: dict[str, Any],
        transform: Callable[[Any], Any],
        schema_group: str,
        ground: Callable[[Any, DocumentEvidence], list[str]],
        ground_evidence: DocumentEvidence | None = None,
        coverage: Callable[[Any], list[str]] | None = None,
    ) -> tuple[Any | None, list[str]]:
        previous_errors: list[str] = []
        attempts_used = 0
        for attempt in range(1, self.max_attempts + 1):
            attempts_used = attempt
            provider_failure = False
            errors: list[str] = []
            response_sha256 = None
            started = time.perf_counter()
            LOGGER.info(
                "提取任务开始 task=%s attempt=%d/%d previousErrors=%d",
                task_id,
                attempt,
                self.max_attempts,
                len(previous_errors),
            )
            try:
                response = _as_llm_response(
                    self.llm_callable(
                        self._messages(task_id, evidence_payload, previous_errors)
                    )
                )
                response_sha256 = hashlib.sha256(
                    response.raw_content.encode("utf-8")
                ).hexdigest()
                if contains_secret_literal(response.raw_content):
                    errors.append("模型输出疑似包含密钥或令牌字面量")
                if response.parse_error:
                    errors.append(response.parse_error)
                payload = _normalize_model_payload(task_id, response.data)
                if not errors and _is_skipped_payload(payload):
                    detail = str(payload.get("reason") or "").strip()
                    skip_message = "模型判定文档缺少本组证据，已跳过"
                    if detail:
                        skip_message += f"：{detail[:200]}"
                    self.traces.append(
                        TaskTrace(
                            task_id=task_id,
                            attempt=attempt,
                            passed=False,
                            errors=[skip_message],
                            response_sha256=response_sha256,
                            skipped=True,
                        )
                    )
                    LOGGER.info(
                        "提取任务跳过 task=%s attempt=%d/%d reason=%s",
                        task_id,
                        attempt,
                        self.max_attempts,
                        detail or "-",
                    )
                    return None, [skip_message]
                if not errors:
                    if not isinstance(payload, dict) or set(payload) != {expected_key}:
                        errors.append(f"顶层必须且只能包含 {expected_key}")
                    else:
                        secret_errors: list[str] = []
                        check_crypto_literals(payload, "$", secret_errors)
                        errors.extend(secret_errors)
                transformed = None
                if not errors:
                    transformed = transform(payload[expected_key])
                    schema_value = (
                        [transformed]
                        if schema_group == "fieldTables"
                        else transformed
                    )
                    errors.extend(
                        validate_group(schema_group, schema_value, self.schema_path)
                    )
                    errors.extend(ground(transformed, ground_evidence or self.evidence))
                    if coverage is not None:
                        errors.extend(coverage(transformed))
            except LLMRequestError as error:
                # 网关/超时类失败不重试：SDK 内部重试已关闭，再用多轮 attempt 放大
                # 只会把一次 120s 的超时拖成几分钟的"无响应"
                errors.append(str(error))
                transformed = None
                provider_failure = True
            except Exception as error:  # noqa: BLE001 - retries normalize payload/schema failures
                errors.append(str(error))
                transformed = None

            self.traces.append(
                TaskTrace(
                    task_id=task_id,
                    attempt=attempt,
                    passed=not errors,
                    errors=errors,
                    response_sha256=response_sha256,
                )
            )
            duration_ms = (time.perf_counter() - started) * 1000
            if not errors:
                LOGGER.info(
                    "提取任务通过 task=%s attempt=%d/%d durationMs=%.1f responseSha256=%s",
                    task_id,
                    attempt,
                    self.max_attempts,
                    duration_ms,
                    (response_sha256 or "-")[:16],
                )
                return transformed, []
            LOGGER.warning(
                "提取任务失败 task=%s attempt=%d/%d durationMs=%.1f errors=%s",
                task_id,
                attempt,
                self.max_attempts,
                duration_ms,
                format_payload(errors, max_chars=2000),
            )
            previous_errors = errors
            if provider_failure:
                LOGGER.error(
                    "提取任务调用失败，跳过剩余重试 task=%s attempt=%d/%d durationMs=%.1f error=%s",
                    task_id,
                    attempt,
                    self.max_attempts,
                    duration_ms,
                    format_payload(errors, max_chars=2000),
                )
                break
        LOGGER.error(
            "提取任务重试耗尽 task=%s attempts=%d finalErrors=%s",
            task_id,
            attempts_used,
            format_payload(previous_errors, max_chars=2000),
        )
        return None, previous_errors


def _document_source_sha256(document_path: Path) -> str:
    """Return the sha256 of the original upload, not of a derived docx.

    PDF uploads are converted to docx in a cache directory that carries a
    ``manifest.json`` recording the source PDF hash; prefer it so IR metadata
    still points at what the user uploaded.
    """
    resolved = Path(document_path).resolve()
    manifest_path = resolved.parent / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
        if isinstance(manifest, dict):
            source_sha256 = str(manifest.get("sourceSha256") or "").strip()
            if source_sha256:
                return source_sha256
    return hashlib.sha256(resolved.read_bytes()).hexdigest()


def extract_document_to_ir(
    document_path: Path,
    *,
    llm_callable: LLMCallable = call_chat_completion,
    max_attempts: int = 3,
    schema_path: Path = DEFAULT_SCHEMA,
    resume_artifact: dict[str, Any] | None = None,
    scan_semantic_consistency: bool = False,
    arbitrate_transactions: bool | None = None,
) -> dict[str, Any]:
    evidence = load_document_evidence(
        document_path,
        header_mapper=build_table_header_mapper(llm_callable),
    )
    source_sha256 = _document_source_sha256(document_path)
    document_file = Path(document_path).resolve()
    LOGGER.info(
        "节点①提取开始 document=%s sizeBytes=%s maxAttempts=%d scanSemanticConsistency=%s resume=%s",
        document_file,
        document_file.stat().st_size if document_file.is_file() else "-",
        max_attempts,
        scan_semantic_consistency,
        bool(resume_artifact),
    )
    started = time.perf_counter()
    if not _has_interface_evidence(evidence):
        reason = (
            "文档中未发现可用于接口规范提取的交易码、字段表、请求/响应报文或服务端点；"
            "请上传接口协议原文（不要上传网络切换方案、会议材料或仅含截图的文档）。"
        )
        pending_item = PendingConfirmation(
            "$.transactions",
            "transactions",
            reason,
            0,
        )
        partial_ir = {
            "irVersion": "1.0.0",
            "transactions": [],
            "fieldTables": [],
            "codeTables": [],
            "cryptography": {},
            "communications": [],
        }
        LOGGER.warning(
            "节点①未发现接口证据 document=%s durationMs=%.1f reason=%s",
            document_file,
            (time.perf_counter() - started) * 1000,
            reason,
        )
        return {
            "artifactVersion": __version__,
            "promptVersion": PROMPT_VERSION,
            "stage": "NODE_1_EXTRACTION",
            "sourceDocument": evidence.source_name,
            "sourceSha256": source_sha256,
            "inputRedactionCount": evidence.redaction_count,
            "complete": False,
            "partialIr": partial_ir,
            "pendingConfirmations": [pending_item.as_dict()],
            "consistencyFindings": [],
            "semanticConsistencyAudit": {
                "status": "skipped",
                "attempts": 0,
                "truncated": False,
                "reasonCode": "NO_INTERFACE_EVIDENCE",
            },
            "extractionStats": _task_statistics(
                [TaskTrace("preflight", 0, False, [reason])]
            ),
            "transactionArbitration": {
                "enabled": False,
                "status": "disabled",
                "droppedCodes": [],
                "reason": "未发现接口证据，未执行交易裁决",
            },
            "fieldSemantics": {
                "enabled": False,
                "status": "skipped",
                "candidateCount": 0,
                "appliedCount": 0,
                "reason": "未发现接口证据，未执行字段语义补全",
            },
            "reconciliation": {
                "status": "skipped",
                "issueCount": 0,
                "issues": [],
            },
            "taskTraces": [
                TaskTrace(
                    "preflight",
                    0,
                    False,
                    [reason],
                ).as_dict()
            ],
        }
    runner = NarrowTaskRunner(
        evidence,
        llm_callable,
        max_attempts=max_attempts,
        schema_path=schema_path,
    )
    pending: list[PendingConfirmation] = []
    seed: dict[str, Any] = {}
    prior_traces: list[dict[str, Any]] = []
    if resume_artifact:
        if resume_artifact.get("sourceSha256") != source_sha256:
            raise ValueError("续跑产物与当前接口文档摘要不一致")
        candidate = resume_artifact.get("partialIr")
        if isinstance(candidate, dict):
            seed = candidate
        if isinstance(resume_artifact.get("taskTraces"), list):
            prior_traces = [
                item for item in resume_artifact["taskTraces"] if isinstance(item, dict)
            ]

    structured_code_tables, dimensions_by_section = _structured_code_tables(evidence)
    structured_transactions = _structured_transactions(evidence)
    inferred_transaction_codes: set[str] = {
        item["transactionCode"]
        for item in structured_transactions
        if item.get("identifierSource") in {"HTTP_ROUTE", "SECTION", "SECTION_HEADING"}
    }
    if not structured_transactions and evidence.field_tables:
        structured_transactions = _section_transaction_candidates(evidence)
        inferred_transaction_codes = {
            item["transactionCode"] for item in structured_transactions
        }
    structured_mode: dict[str, bool | dict[str, bool]] = {
        "transactions": bool(structured_transactions),
        "fieldTables": {},
        "codeTables": bool(structured_code_tables),
        "cryptography": False,
        "communications": False,
    }

    def record_structured(
        task_id: str,
        group_name: str,
        value: Any,
        *,
        wrap_field_table: bool = False,
    ) -> list[str]:
        schema_value = [value] if wrap_field_table else value
        failures = validate_group(group_name, schema_value, schema_path)
        runner.traces.append(
            TaskTrace(task_id, 0, not failures, failures, reused=False)
        )
        return failures

    def reusable(
        task_id: str,
        group_name: str,
        value: Any,
        ground: Callable[[Any, DocumentEvidence], list[str]],
        *,
        wrap_field_table: bool = False,
    ) -> bool:
        if value is None:
            return False
        schema_value = [value] if wrap_field_table else value
        errors = validate_group(group_name, schema_value, schema_path)
        errors.extend(ground(value, evidence))
        if errors:
            return False
        runner.traces.append(TaskTrace(task_id, 0, True, [], reused=True))
        return True

    transactions = seed.get("transactions")
    if reusable("transactions", "transactions", transactions, _ground_transactions):
        errors = []
    elif structured_mode["transactions"]:
        transactions = structured_transactions
        errors = record_structured("transactions", "transactions", transactions)
        if errors:
            pending.append(
                PendingConfirmation(
                    "$.transactions",
                    "transactions",
                    "已从字段表识别交易代码和名称，但文档未明确 HTTP 或 SOCKET 入口类型；"
                    "请为每笔交易补充 entryType",
                    0,
                )
            )
        if inferred_transaction_codes:
            source_labels = {
                "HTTP_ROUTE": "接口地址",
                "SECTION": "章节标题",
                "SECTION_HEADING": "章节标题",
            }
            details = "；".join(
                f"{code}（{source_labels.get(_identifier_source(evidence, code), '推断')}）"
                for code in sorted(inferred_transaction_codes)
            )
            pending.append(
                PendingConfirmation(
                    "$.transactions",
                    "transactions",
                    "文档未声明业务交易码，已按接口地址/章节标题推断接口标识："
                    f"{details}；请确认或替换为银行真实标识",
                    0,
                )
            )
    else:
        transactions, errors = runner.run(
            "transactions",
            "transactions",
            evidence.topic_payload("transactions"),
            lambda value: value,
            "transactions",
            _ground_transactions,
        )
    if transactions is None:
        transactions = []
        pending.append(
            PendingConfirmation("$.transactions", "transactions", "; ".join(errors), max_attempts)
        )
    else:
        transactions = _drop_crypto_explanation_transactions(transactions, evidence)

    pending.extend(_unidentified_field_tables(evidence))

    shared_definitions = _shared_payload_definitions(
        evidence, dimensions_by_section
    )
    references, named_blocks = _section_references(
        evidence, shared_definitions, dimensions_by_section
    )
    shared_codes = _shared_definition_codes(shared_definitions, references)
    if shared_codes:
        remaining = [
            item
            for item in transactions
            if str(item.get("transactionCode") or "") not in shared_codes
        ]
        if remaining:
            transactions = remaining

    arbitration_enabled = (
        _transaction_arbitration_enabled()
        if arbitrate_transactions is None
        else arbitrate_transactions
    )
    transaction_arbitration: dict[str, Any] = {
        "enabled": arbitration_enabled,
        "status": "disabled",
        "droppedCodes": [],
        "reason": "",
    }
    if arbitration_enabled and transactions:
        transactions, transaction_arbitration = _arbitrate_transactions(
            transactions, evidence, llm_callable
        )
        runner.traces.append(
            TaskTrace(
                "transactions:arbitration",
                1,
                transaction_arbitration.get("status") == "ok",
                [
                    "模型裁决剔除交易候选："
                    + "、".join(transaction_arbitration.get("droppedCodes") or [])
                ]
                if transaction_arbitration.get("droppedCodes")
                else [],
            )
        )

    transaction_codes = [
        item["transactionCode"]
        for item in transactions
        if isinstance(item, dict) and item.get("transactionCode")
    ]
    structured_fields_by_transaction = {
        item["transactionCode"]: item
        for item in _structured_field_tables(
            evidence,
            transaction_codes,
            dimensions_by_section,
            llm_callable,
        )
    }
    _apply_reference_fields(
        structured_fields_by_transaction,
        references,
        shared_definitions,
        named_blocks,
    )
    enum_code_tables = _structured_enum_code_tables(
        list(structured_fields_by_transaction.values()), evidence
    )
    if enum_code_tables:
        existing_ids = {item["codeSetId"] for item in structured_code_tables}
        structured_code_tables.extend(
            item
            for item in enum_code_tables
            if item["codeSetId"] not in existing_ids
        )
        structured_mode["codeTables"] = bool(structured_code_tables)
    field_modes = {
        transaction_code: transaction_code in structured_fields_by_transaction
        for transaction_code in transaction_codes
    }
    structured_mode["fieldTables"] = field_modes
    structured_cryptography = _structured_cryptography(evidence, transaction_codes)
    structured_communications = _structured_communications(
        evidence, transaction_codes
    )
    # crypto/comms 的结构化证据不依赖字段表：只要证据本身成立就走结构化，
    # 避免字段表为空时白跑两次 LLM（内网文档常见字段表不可解析）。
    structured_mode["cryptography"] = bool(structured_cryptography.get("policies"))
    structured_mode["communications"] = any(
        any(
            key in communication
            for key in ("entryType", "messageFormat", "characterEncoding")
        )
        for communication in structured_communications
    )

    seed_field_tables = {
        item.get("transactionCode"): item
        for item in seed.get("fieldTables", [])
        if isinstance(item, dict)
    }
    field_tables: list[dict[str, Any]] = []
    for transaction in transactions:
        transaction_code = transaction["transactionCode"]
        field_table = seed_field_tables.get(transaction_code)
        if reusable(
            f"fieldTables:{transaction_code}",
            "fieldTables",
            field_table,
            _ground_field_table,
            wrap_field_table=True,
        ):
            errors = []
        elif field_modes.get(transaction_code, False):
            field_table = structured_fields_by_transaction[transaction_code]
            errors = record_structured(
                f"fieldTables:{transaction_code}",
                "fieldTables",
                field_table,
                wrap_field_table=True,
            )
            errors.extend(_field_table_coverage_errors(field_table, evidence))
        else:
            scoped_evidence = evidence.transaction_evidence(
                transaction_code, transaction_codes
            )

            def normalize_expected_field_table(
                value: Any, expected_code: str = transaction_code
            ) -> dict[str, Any]:
                normalized = _normalize_field_table(value)
                if normalized["transactionCode"] != expected_code:
                    raise ValueError(
                        f"模型返回了其他交易的字段表: "
                        f"{normalized['transactionCode']}"
                    )
                return normalized

            field_table, errors = runner.run(
                f"fieldTables:{transaction_code}",
                "fieldTable",
                evidence.field_payload(transaction_code, transaction_codes),
                normalize_expected_field_table,
                "fieldTables",
                _ground_field_table,
                scoped_evidence,
                coverage=lambda table: _field_table_coverage_errors(table, evidence),
            )
        if field_table is None:
            pending.append(
                PendingConfirmation(
                    f"$.fieldTables[{transaction_code}]",
                    f"fieldTables:{transaction_code}",
                    "; ".join(errors),
                    max_attempts,
                )
            )
        elif field_table["transactionCode"] != transaction_code:
            pending.append(
                PendingConfirmation(
                    f"$.fieldTables[{transaction_code}].transactionCode",
                    f"fieldTables:{transaction_code}",
                    "模型返回了其他交易的字段表",
                    max_attempts,
                )
            )
        else:
            field_tables.append(field_table)
            if errors:
                pending.extend(
                    _field_error_pendings(errors, transaction_code)
                )

    code_tables = seed.get("codeTables")
    if reusable("codeTables", "codeTables", code_tables, _ground_code_tables):
        errors = []
    elif structured_mode["codeTables"]:
        code_tables = structured_code_tables
        errors = record_structured("codeTables", "codeTables", code_tables)
        if errors:
            pending.append(
                PendingConfirmation(
                    "$.codeTables",
                    "codeTables",
                    "; ".join(errors),
                    0,
                )
            )
    else:
        code_tables, errors = runner.run(
            "codeTables",
            "codeTables",
            evidence.code_payload(),
            lambda value: value,
            "codeTables",
            _ground_code_tables,
        )
    if code_tables is None:
        code_tables = []
        pending.append(
            PendingConfirmation("$.codeTables", "codeTables", "; ".join(errors), max_attempts)
        )

    for declaration_table in _declaration_code_tables(evidence):
        if declaration_table["codeSetId"] not in {
            str(table.get("codeSetId"))
            for table in code_tables
            if isinstance(table, dict)
        }:
            code_tables.append(declaration_table)

    cryptography = seed.get("cryptography")
    if reusable("cryptography", "cryptography", cryptography, _ground_crypto):
        errors = []
    elif structured_mode["cryptography"]:
        cryptography = structured_cryptography
        errors = record_structured(
            "cryptography", "cryptography", cryptography
        )
        if errors:
            pending.append(
                PendingConfirmation(
                    "$.cryptography",
                    "cryptography",
                    "已识别 SM2、SM4、ECB 和每请求临时密钥等加密线索，"
                    "但文档未提供开关配置引用、密钥引用名或完整密文编码；请核对并补全",
                    0,
                )
            )
    else:
        cryptography, errors = runner.run(
            "cryptography",
            "cryptography",
            evidence.topic_payload("cryptography"),
            lambda value: value,
            "cryptography",
            _ground_crypto,
        )
    if cryptography is None:
        cryptography = {}
        pending.append(
            PendingConfirmation("$.cryptography", "cryptography", "; ".join(errors), max_attempts)
        )

    field_semantics_audit = (
        dict(resume_artifact["fieldSemantics"])
        if isinstance(resume_artifact, dict)
        and isinstance(resume_artifact.get("fieldSemantics"), dict)
        else _enrich_field_semantics(field_tables, llm_callable)
    )
    if field_semantics_audit.get("appliedCount") or field_semantics_audit.get(
        "status"
    ) in {"error", "invalid"}:
        runner.traces.append(
            TaskTrace(
                "fieldSemantics",
                1,
                field_semantics_audit.get("status") == "ok",
                []
                if field_semantics_audit.get("status") == "ok"
                else [str(field_semantics_audit.get("reason") or "")],
            )
        )

    reconciliation = _reconcile_field_tables(field_tables, code_tables, evidence)
    for issue in reconciliation["issues"][:_MAX_RECONCILIATION_PENDING]:
        pending.append(
            PendingConfirmation(
                path=issue["path"],
                task_id=f"fieldTables:{issue['transactionCode']}",
                reason=issue["message"],
                attempts=1,
            )
        )

    field_tables = _mark_encrypted_payloads(field_tables, cryptography)

    communications = seed.get("communications")
    derived_endpoints: list[dict[str, str]] = []
    if reusable(
        "communications", "communications", communications, _ground_communications
    ):
        errors = []
    elif structured_mode["communications"]:
        errors = []
        communications = _backfill_http_endpoints(
            structured_communications, evidence, derived_endpoints
        )
        errors = record_structured(
            "communications", "communications", communications
        )
        if errors:
            pending.append(
                PendingConfirmation(
                    "$.communications",
                    "communications",
                    "已识别交易与 JSON 报文格式，但文档未完整说明 HTTP/Socket、"
                    "字符集、路由策略以及端点或帧格式；请核对并补全",
                    0,
                )
            )
    else:
        communications, errors = runner.run(
            "communications",
            "communications",
            evidence.topic_payload("communications"),
            lambda value: value,
            "communications",
            _ground_communications,
        )
    if communications is None:
        communications = []
        pending.append(
            PendingConfirmation("$.communications", "communications", "; ".join(errors), max_attempts)
        )
    else:
        communications = _backfill_http_endpoints(
            communications, evidence, derived_endpoints
        )
    if derived_endpoints:
        note = "；".join(
            f"{item['transactionCode']} → {item['endpointPath']}"
            for item in derived_endpoints
        )
        reason = (
            "部分接口未在文档中给出地址，已按接口语义生成端点路径（DERIVED_SEMANTIC）："
            if _document_http_endpoints(evidence)
            else "文档未给出接口地址，已按接口语义生成端点路径（DERIVED_SEMANTIC）："
        )
        _append_pending_reason(
            pending,
            "$.communications",
            "communications",
            f"{reason}{note}；请确认或替换为银行真实地址",
        )

    partial_ir = {
        "irVersion": "1.0.0",
        "transactions": transactions,
        "fieldTables": field_tables,
        "codeTables": code_tables,
        "cryptography": cryptography,
        "communications": communications,
    }
    message_envelopes = _structured_message_envelopes(
        evidence, transaction_codes, dimensions_by_section
    )
    if message_envelopes:
        partial_ir["messageEnvelopes"] = message_envelopes
    cross_errors = validate_predecision_ir(partial_ir)
    if cross_errors:
        structured_values = [
            value
            for group, value in structured_mode.items()
            if group != "fieldTables"
        ]
        has_structured_evidence = any(bool(value) for value in structured_values) or any(
            field_modes.values()
        )
        prefix = "部分结构化证据已保留；" if has_structured_evidence else ""
        reason = f"{prefix}{'; '.join(cross_errors)}"
        pending.append(
            PendingConfirmation("$", "crossGroupValidation", reason, 0)
        )

    consistency_findings = validate_protocol_evidence(partial_ir, evidence)
    semantic_audit: dict[str, Any] = {
        "status": "skipped",
        "attempts": 0,
        "truncated": False,
        "reasonCode": "SEMANTIC_SCAN_DISABLED",
    }
    if scan_semantic_consistency:
        semantic_findings, semantic_audit = detect_natural_language_conflicts(
            partial_ir,
            evidence,
            llm_callable,
        )
        consistency_findings.extend(semantic_findings)

    extraction_stats = _task_statistics(runner.traces)
    LOGGER.info(
        "节点①提取完成 document=%s complete=%s transactions=%d fieldTables=%d "
        "codeTables=%d pending=%d consistencyFindings=%d taskTraces=%d "
        "successRate=%.2f retryRate=%.2f durationMs=%.1f",
        document_file,
        not pending,
        len(transactions),
        len(field_tables),
        len(code_tables),
        len(pending),
        len(consistency_findings),
        len(runner.traces),
        extraction_stats["successRate"],
        extraction_stats["retryRate"],
        (time.perf_counter() - started) * 1000,
    )
    return {
        "artifactVersion": __version__,
        "promptVersion": PROMPT_VERSION,
        "stage": "NODE_1_EXTRACTION",
        "sourceDocument": evidence.source_name,
        "sourceSha256": source_sha256,
        "inputRedactionCount": evidence.redaction_count,
        "complete": not pending,
        "partialIr": partial_ir,
        "pendingConfirmations": [item.as_dict() for item in pending],
        "consistencyFindings": consistency_findings,
        "semanticConsistencyAudit": semantic_audit,
        "extractionStats": extraction_stats,
        "transactionArbitration": transaction_arbitration,
        "fieldSemantics": field_semantics_audit,
        "reconciliation": reconciliation,
        "transactionIdentifiers": [
            {
                "transactionCode": item["transactionCode"],
                "identifierSource": item.get("identifierSource", "TRANSACTION_CODE"),
            }
            for item in transactions
            if isinstance(item, dict) and item.get("transactionCode")
        ],
        "taskTraces": [*prior_traces, *(trace.as_dict() for trace in runner.traces)],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="节点①：接口文档五个窄任务 LLM 提取")
    parser.add_argument("--document", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--resume", type=Path, help="复用同一文档上次已通过的窄任务")
    parser.add_argument(
        "--scan-semantic-consistency",
        action="store_true",
        help="调用模型检测必须附两段原文引用的自然语言候选矛盾",
    )
    parser.add_argument(
        "--arbitrate-transactions",
        action="store_true",
        default=None,
        help=(
            "调用模型裁决交易候选（默认关闭，也可用 "
            f"{TRANSACTION_ARBITRATION_ENV}=on 开启）"
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        resume_artifact = None
        if args.resume:
            resume_artifact = json.loads(args.resume.read_text(encoding="utf-8"))
        artifact = extract_document_to_ir(
            args.document,
            max_attempts=args.max_attempts,
            schema_path=args.schema,
            resume_artifact=resume_artifact,
            scan_semantic_consistency=args.scan_semantic_consistency,
            arbitrate_transactions=args.arbitrate_transactions,
        )
    except (OSError, ValueError) as error:
        print(f"节点①启动失败: {error}", file=sys.stderr)
        return 2
    write_text(
        args.output.resolve(),
        json.dumps(artifact, ensure_ascii=False, indent=2, sort_keys=True),
    )
    print(
        f"节点①{'完成' if artifact['complete'] else '待确认'}: "
        f"{len(artifact['taskTraces'])} 条任务审计记录, "
        f"{len(artifact['pendingConfirmations'])} 个待确认项 | {args.output.resolve()}"
    )
    return 0 if artifact["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
