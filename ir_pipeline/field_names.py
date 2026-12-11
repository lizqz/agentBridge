"""Translate IR field names into legal Java identifiers at decision time.

Extraction intentionally keeps the document's original field names (often
Chinese) so reviewers can confirm them against the evidence. Node 3 is the
point where names must become implementable: English identifiers are
lowerCamel-cased, common financial terms use a deterministic dictionary, and
anything still unknown is translated once by the LLM with a safe fallback.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any

from ir_engine.common import is_java_identifier
from ir_pipeline.extractor import LLMCallable, _as_llm_response

LOGGER = logging.getLogger(__name__)

_DIRECTION_KEYS = ("requestFields", "responseFields")
_KEY_CLEAN_RE = re.compile(
    r"[\s\u3000（）()【】\[\]{}<>《》\"'`·、，,。.;；:：/\\_\-]+"
)
_RESERVED_RE = re.compile(
    r"^(?:备用字段|备用|预留字段|保留字段)\s*[（(]?\s*(\d+)\s*[）)]?$"
)

# Deterministic translations for common settlement/interface field names.
# Extend this table when new documents introduce recurring vocabulary.
FIELD_TRANSLATIONS: dict[str, str] = {
    "日期": "date",
    "交易日期": "transactionDate",
    "主机日期": "hostDate",
    "起始日期": "startDate",
    "结束日期": "endDate",
    "时间": "time",
    "时间戳": "timestamp",
    "交易机构号": "transactionOrgNo",
    "机构号": "orgNo",
    "批量编号": "batchNo",
    "批次号": "batchNo",
    "类别": "category",
    "类型": "type",
    "币种": "currency",
    "钞汇": "cashRemittance",
    "总笔数": "totalCount",
    "总金额": "totalAmount",
    "成功笔数": "successCount",
    "成功金额": "successAmount",
    "失败笔数": "failureCount",
    "失败金额": "failureAmount",
    "记录数": "recordCount",
    "摘要": "summary",
    "摘要说明": "summary",
    "序号": "serialNo",
    "流水号": "serialNo",
    "交易流水号": "transactionSerialNo",
    "主机流水号": "hostSerialNo",
    "金额": "amount",
    "交易金额": "transactionAmount",
    "手续费": "feeAmount",
    "付方账号": "payerAccountNo",
    "付方户名": "payerName",
    "付方余额": "payerBalance",
    "收方账号": "payeeAccountNo",
    "收方户名": "payeeName",
    "收方余额": "payeeBalance",
    "账号": "accountNo",
    "户名": "accountName",
    "余额": "balance",
    "账户状态": "accountStatus",
    "开户行": "bankName",
    "响应码": "responseCode",
    "响应信息": "responseMessage",
    "错误码": "errorCode",
    "错误信息": "errorMessage",
    "回执编号": "receiptNo",
    "银行扩展": "bankExtension",
    "循环开始": "loopStart",
    "循环结束": "loopEnd",
    "循环体开始": "loopStart",
    "循环体结束": "loopEnd",
    "文件列表": "fileList",
    "文件名": "fileName",
    "文件路径": "filePath",
    "文件大小": "fileSize",
    "客户号": "customerNo",
    "证件号": "idNumber",
    "证件号码": "idNumber",
    "证件类型": "idType",
    "手机号": "mobileNo",
    "手机号码": "mobileNo",
    "地址": "address",
    "用途": "purpose",
    "附言": "postscript",
    "备注": "remark",
    "说明": "description",
    "状态": "status",
    "结果": "result",
    "校验码": "checkCode",
    "签名": "signature",
    "冲正标志": "reversalFlag",
    "保留字段": "reservedField",
    "页码": "pageNo",
    "每页条数": "pageSize",
    "查询条件": "queryCondition",
}

_BUILTIN_BY_KEY = {
    _KEY_CLEAN_RE.sub("", name).casefold(): java_name
    for name, java_name in FIELD_TRANSLATIONS.items()
}


def _clean_key(value: str) -> str:
    return _KEY_CLEAN_RE.sub("", str(value)).casefold()


def to_lower_camel(value: str) -> str | None:
    """Return a legal lowerCamel name for ASCII identifiers, else ``None``."""
    text = str(value or "").strip()
    if not text or any(ord(char) > 127 for char in text):
        return None
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", text) if part]
    if not parts:
        return None
    head = parts[0]
    if head.isupper() and len(head) > 1:
        head = head.lower()
    else:
        head = head[0].lower() + head[1:]
    tail = "".join(part[0].upper() + part[1:].lower() for part in parts[1:])
    candidate = head + tail
    if not candidate:
        return None
    if candidate[0].isdigit():
        candidate = f"field{candidate}"
    return candidate if is_java_identifier(candidate) else None


def static_java_field_name(value: str) -> tuple[str | None, str]:
    """Resolve a document field name without calling the model."""
    original = str(value or "").strip()
    camel = to_lower_camel(original)
    if camel:
        return camel, "english"
    reserved = _RESERVED_RE.match(original)
    if reserved:
        return f"reservedField{int(reserved.group(1))}", "builtin"
    translated = _BUILTIN_BY_KEY.get(_clean_key(original))
    if translated:
        return translated, "builtin"
    return None, ""


def _unique_name(candidate: str, used: set[str]) -> str:
    name = candidate
    if not name or not name[0].isalpha():
        name = f"field{name}"
    if name not in used:
        used.add(name)
        return name
    suffix = 2
    while f"{name}{suffix}" in used:
        suffix += 1
    result = f"{name}{suffix}"
    used.add(result)
    return result


def _map_tree(
    field: dict[str, Any],
    transaction_code: str,
    direction: str,
    used: set[str],
    mappings: list[dict[str, Any]],
    pending: dict[str, dict[str, Any]],
    counts: dict[str, int],
) -> None:
    original = str(field.get("name", "")).strip()
    candidate, source = static_java_field_name(original)
    if candidate is None:
        candidate = f"unknownField{len(mappings) + 1}"
        source = "fallback"
    java_name = _unique_name(candidate, used)
    if original and original != java_name:
        # 保留文档原名，XML 报文必须按文档中的元素名输出。
        field["documentName"] = field.get("documentName") or original
    field["name"] = java_name
    mapping = {
        "transactionCode": transaction_code,
        "direction": direction,
        "original": original,
        "javaName": java_name,
        "source": source,
    }
    mappings.append(mapping)
    counts[source] = counts.get(source, 0) + 1
    if source == "fallback":
        entry = pending.setdefault(
            original,
            {
                "field": original,
                "descriptions": [],
                "transactionCodes": set(),
                "targets": [],
            },
        )
        description = str(field.get("description", "")).strip()
        if description and description not in entry["descriptions"]:
            entry["descriptions"].append(description)
        entry["transactionCodes"].add(transaction_code)
        entry["targets"].append((field, mapping, used))
    for child in field.get("subFields") or []:
        if isinstance(child, dict):
            _map_tree(
                child,
                transaction_code,
                direction,
                used,
                mappings,
                pending,
                counts,
            )


def _translation_messages(
    pending: dict[str, dict[str, Any]],
    previous_errors: list[str],
) -> list[dict[str, str]]:
    payload = {
        "fields": [
            {
                "field": entry["field"],
                "descriptions": entry["descriptions"],
                "transactionCodes": sorted(entry["transactionCodes"]),
            }
            for entry in pending.values()
        ],
        "previousValidationErrors": previous_errors,
    }
    return [
        {
            "role": "system",
            "content": (
                "[IR_FIELD_NAME_MAPPING]\n"
                "将中文字段名翻译为合法 Java lowerCamelCase 字段名。只输出 JSON 对象，"
                '结构为 {"mappings":[{"field":"原字段名","javaName":"javaName"}]}，'
                "不得输出解释或其他键。javaName 只能包含 ASCII 字母和数字，"
                "首字母小写，不能是 Java 关键字；同一原字段名必须返回相同结果。"
                "优先完整英文单词，语义无法确定时使用通用业务命名，不要使用拼音。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False),
        },
    ]


def _translate_with_llm(
    pending: dict[str, dict[str, Any]],
    llm_callable: LLMCallable | None,
    max_attempts: int,
) -> tuple[dict[str, str], int, str | None]:
    if not pending or llm_callable is None:
        return {}, 0, None
    previous_errors: list[str] = []
    attempts = 0
    for attempt in range(1, max(1, max_attempts) + 1):
        attempts = attempt
        try:
            response = _as_llm_response(
                llm_callable(_translation_messages(pending, previous_errors))
            )
            if response.parse_error:
                raise ValueError(response.parse_error)
            payload = response.data
            if not isinstance(payload, dict):
                raise TypeError("输出必须是 JSON 对象")
            items = payload.get("mappings")
            if not isinstance(items, list):
                raise TypeError("输出缺少 mappings 数组")
            accepted: dict[str, str] = {}
            errors: list[str] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                field_name = str(item.get("field", "")).strip()
                java_name = str(item.get("javaName", "")).strip()
                if field_name not in pending:
                    continue
                if java_name and not java_name[0].islower():
                    java_name = java_name[0].lower() + java_name[1:]
                if not is_java_identifier(java_name):
                    errors.append(f"{field_name}: {java_name} 不是合法 Java 字段名")
                    continue
                accepted[field_name] = java_name
            missing = sorted(set(pending) - set(accepted))
            if missing:
                errors.append("缺少映射: " + "、".join(missing))
            if errors:
                previous_errors = errors
                LOGGER.warning(
                    "字段名 LLM 映射校验失败 attempt=%d/%d errors=%s",
                    attempt,
                    max_attempts,
                    errors,
                )
                continue
            return accepted, attempts, None
        except Exception as error:  # noqa: BLE001 - model failures fall back
            previous_errors = [str(error)]
            LOGGER.warning(
                "字段名 LLM 映射失败 attempt=%d/%d error=%s",
                attempt,
                max_attempts,
                error,
            )
    return {}, attempts, "; ".join(previous_errors)


def build_field_name_mapping(
    partial_ir: dict[str, Any],
    *,
    llm_callable: LLMCallable | None = None,
    max_attempts: int = 2,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a deep-copied IR with Java-safe field names plus a report."""
    mapped_ir = copy.deepcopy(partial_ir)
    mappings: list[dict[str, Any]] = []
    pending: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = {"english": 0, "builtin": 0, "llm": 0, "fallback": 0}

    for table in mapped_ir.get("fieldTables", []) or []:
        if not isinstance(table, dict):
            continue
        transaction_code = str(table.get("transactionCode", ""))
        for direction in _DIRECTION_KEYS:
            used: set[str] = set()
            for field in table.get(direction, []) or []:
                if isinstance(field, dict):
                    _map_tree(
                        field,
                        transaction_code,
                        direction,
                        used,
                        mappings,
                        pending,
                        counts,
                    )

    translated, attempts, error = _translate_with_llm(
        pending,
        llm_callable,
        max_attempts,
    )
    for original, java_name in translated.items():
        for field, mapping, used in pending[original]["targets"]:
            used.discard(mapping["javaName"])
            unique = _unique_name(java_name, used)
            field["name"] = unique
            mapping["javaName"] = unique
            mapping["source"] = "llm"
            counts["fallback"] = max(0, counts.get("fallback", 0) - 1)
            counts["llm"] = counts.get("llm", 0) + 1

    report = {
        "mappingCount": len(mappings),
        "bySource": counts,
        "llmAttempts": attempts,
        "llmError": error,
        "unresolvedCount": max(0, counts.get("fallback", 0)),
        "mappings": mappings,
    }
    LOGGER.info(
        "IR 字段名映射完成 total=%d english=%d builtin=%d llm=%d fallback=%d",
        report["mappingCount"],
        counts.get("english", 0),
        counts.get("builtin", 0),
        counts.get("llm", 0),
        counts.get("fallback", 0),
    )
    if counts.get("fallback"):
        LOGGER.warning(
            "仍有字段名使用占位名 unresolved=%d error=%s",
            counts["fallback"],
            error,
        )
    return mapped_ir, report