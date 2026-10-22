"""阶段 ⓪.5：文档质量门禁（纯规则引擎，不调用 LLM）。

在 LLM 提取之前，判定文档是否具备进入提取流程的最低质量。
含完整性门禁、多源冲突检测与仲裁、置信度分层。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ir_pipeline.document import DocumentEvidence
from ir_pipeline.normalizer import NormalizerReport


# 必填章节与可选章节定义
REQUIRED_SECTIONS = (
    "communication",       # 通信方式定义
    "message_format",       # 报文格式定义
    "transaction_list",     # 交易清单
    "field_table",          # 字段表（每个交易至少一张）
)
OPTIONAL_SECTIONS = (
    "code_tables",          # 码值表
    "error_codes",          # 错误码表
    "file_transfer",        # 文件传输规范
    "cryptography",         # 加解密规范
)

# 来源优先级（仲裁用）：索引越小优先级越高
SOURCE_PRIORITY = (
    "revision_record",
    "main_body",
    "appendix",
    "sample_message",
)

# 置信度分层定义
CONFIDENCE_TIERS = {
    "HIGH": {
        "sources": ("structured_table", "explicit_definition"),
        "description": "来自明确表格或显式定义，可直接使用",
        "humanReview": "抽查",
    },
    "MEDIUM": {
        "sources": ("sample_message", "cross_reference"),
        "description": "来自样例报文或交叉引用，需人工确认",
        "humanReview": "逐项确认",
    },
    "LOW": {
        "sources": ("prose_description", "llm_inference"),
        "description": "来自散文描述或 LLM 推断，必须人工确认",
        "humanReview": "对照原文核对，默认不进入 IR",
    },
}


@dataclass
class ConflictRecord:
    """冲突记录。"""
    transaction: str
    field: str
    kind: str  # FIELD_DEFINITION / CODE_VALUE / REQUIRED_FLAG / TRANSACTION_EXISTENCE
    sources: dict[str, Any]
    arbitration: str | None = None
    reason: str = ""
    auto_resolved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "transaction": self.transaction,
            "field": self.field,
            "kind": self.kind,
            "sources": self.sources,
            "arbitration": self.arbitration,
            "reason": self.reason,
            "autoResolved": self.auto_resolved,
        }


@dataclass
class GateReport:
    """质量门禁报告。"""
    gate_version: str = "2.1"
    completeness: dict[str, Any] = field(default_factory=dict)
    conflicts: dict[str, Any] = field(default_factory=dict)
    confidence_distribution: dict[str, int] = field(default_factory=lambda: {"HIGH": 0, "MEDIUM": 0, "LOW": 0})
    inference: dict[str, Any] = field(default_factory=lambda: {"enabled": False, "candidates": []})
    action: str = "accept"  # accept | reject | human

    def to_dict(self) -> dict[str, Any]:
        return {
            "gateVersion": self.gate_version,
            "completeness": self.completeness,
            "conflicts": self.conflicts,
            "confidenceDistribution": self.confidence_distribution,
            "inference": self.inference,
            "action": self.action,
        }


# ---------- 完整性门禁 ----------

def _find_section(evidence: DocumentEvidence, section: str) -> bool:
    """检查文档证据中是否包含指定章节。"""
    text = evidence.text.lower()
    if section == "communication":
        return bool(evidence.tables or evidence.paragraphs) and any(
            kw in text for kw in ("tcp", "http", "socket", "mq", "通信", "连接", "长连接", "短连接")
        )
    if section == "message_format":
        return any(
            kw in text for kw in ("xml", "json", "fixed", "delimiter", "报文", "定长", "分隔符")
        )
    if section == "transaction_list":
        return bool(evidence.field_tables) or bool(
            any(kw in text for kw in ("交易", "接口", "transaction", "BDC", "交易码"))
        )
    if section == "field_table":
        return bool(evidence.field_tables) or bool(evidence.tables)
    if section == "code_tables":
        return bool(evidence.code_tables)
    if section == "error_codes":
        return any(kw in text for kw in ("错误码", "返回码", "error", "失败码"))
    if section == "file_transfer":
        return any(kw in text for kw in ("文件传输", "file", "dat", ".dat"))
    if section == "cryptography":
        return any(kw in text for kw in ("加解密", "加密", "签名", "3des", "rsa", "密码"))
    return False


def _check_completeness(evidence: DocumentEvidence) -> dict[str, Any]:
    """完整性门禁：检查必填和可选章节。"""
    missing_required = [
        s for s in REQUIRED_SECTIONS if not _find_section(evidence, s)
    ]
    missing_optional = [
        s for s in OPTIONAL_SECTIONS if not _find_section(evidence, s)
    ]
    can_proceed = not missing_required
    if missing_required:
        return {
            "canProceed": False,
            "missingRequired": missing_required,
            "missingOptional": missing_optional,
            "reason": "文档缺失必填章节",
            "action": "拒绝进入提取流程，请补充文档后重试",
        }
    return {
        "canProceed": True,
        "missingRequired": [],
        "missingOptional": missing_optional,
        "action": "继续提取，缺失可选章节写入 unresolved",
    }


# ---------- 多源冲突检测 ----------

def _detect_conflicts(evidence: DocumentEvidence) -> list[ConflictRecord]:
    """检测字段定义冲突、码值冲突、必输性冲突。

    当前实现基于 DocumentEvidence 的 field_tables 和 code_tables，
    检测同一交易下重复字段名但类型/必输性不一致的情况。
    """
    conflicts: list[ConflictRecord] = []

    # 检测字段表内同名字段类型/必输性冲突
    for ft in evidence.field_tables:
        tx_code = ft.get("transactionCode", "")
        seen: dict[str, list[dict[str, Any]]] = {}
        for direction in ("requestFields", "responseFields"):
            fields = ft.get(direction, [])
            if not isinstance(fields, list):
                continue
            for f in fields:
                if not isinstance(f, dict):
                    continue
                name = f.get("name", "")
                if name in seen:
                    for prev in seen[name]:
                        prev_type = str(prev.get("type", {}))
                        curr_type = str(f.get("type", {}))
                        if prev_type != curr_type:
                            conflicts.append(ConflictRecord(
                                transaction=tx_code,
                                field=name,
                                kind="FIELD_DEFINITION",
                                sources={
                                    f"occurrence_{len(seen[name])}": prev,
                                    f"occurrence_{len(seen[name]) + 1}": f,
                                },
                            ))
                        if prev.get("required") != f.get("required"):
                            conflicts.append(ConflictRecord(
                                transaction=tx_code,
                                field=name,
                                kind="REQUIRED_FLAG",
                                sources={
                                    "first": {"required": prev.get("required")},
                                    "second": {"required": f.get("required")},
                                },
                            ))
                seen.setdefault(name, []).append(f)

    # 检测码表冲突：相同 codeSetId 但 values 不一致
    code_map: dict[str, list[dict[str, Any]]] = {}
    for ct in evidence.code_tables:
        csid = ct.get("codeSetId", "")
        code_map.setdefault(csid, []).append(ct)
    for csid, tables in code_map.items():
        if len(tables) < 2:
            continue
        base_values = {str(v.get("code")): v.get("meaning") for v in tables[0].get("values", []) if isinstance(v, dict)}
        for other in tables[1:]:
            other_values = {str(v.get("code")): v.get("meaning") for v in other.get("values", []) if isinstance(v, dict)}
            # 找出码值差异
            for code, meaning in other_values.items():
                if code in base_values and base_values[code] != meaning:
                    conflicts.append(ConflictRecord(
                        transaction="",
                        field=csid,
                        kind="CODE_VALUE",
                        sources={
                            "first": {code: base_values[code]},
                            "second": {code: meaning},
                        },
                    ))

    return conflicts


def _arbitrate(conflict: ConflictRecord) -> ConflictRecord:
    """确定性仲裁。"""
    sources = conflict.sources
    # 按来源优先级仲裁
    for src in SOURCE_PRIORITY:
        if src in sources:
            conflict.arbitration = src
            conflict.reason = f"{src} 优先级最高"
            conflict.auto_resolved = True
            return conflict
    # 无法自动仲裁
    conflict.arbitration = None
    conflict.reason = "无法自动仲裁，需人工确认"
    conflict.auto_resolved = False
    return conflict


def _detect_and_arbitrate(evidence: DocumentEvidence) -> dict[str, Any]:
    """检测并仲裁冲突。"""
    conflicts = _detect_conflicts(evidence)
    resolved = []
    unresolved = []
    for c in conflicts:
        _arbitrate(c)
        if c.auto_resolved:
            resolved.append(c)
        else:
            unresolved.append(c)
    return {
        "total": len(conflicts),
        "autoResolved": len(resolved),
        "unresolved": len(unresolved),
        "details": [c.to_dict() for c in conflicts],
        "unresolvedItems": [c.to_dict() for c in unresolved],
    }


# ---------- 置信度分层 ----------

def _assign_confidence(evidence: DocumentEvidence) -> dict[str, int]:
    """为提取事实标注置信度并统计分布。"""
    dist = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}

    # 字段表中的字段 → HIGH（来自结构化表格）
    for ft in evidence.field_tables:
        for direction in ("requestFields", "responseFields", "fields"):
            fields = ft.get(direction, []) if isinstance(ft, dict) else []
            if isinstance(fields, list):
                dist["HIGH"] += len(fields)

    # 码表 → HIGH
    for ct in evidence.code_tables:
        values = ct.get("values", []) if isinstance(ct, dict) else []
        dist["HIGH"] += len(values) if isinstance(values, list) else 0

    # 样例报文 → MEDIUM
    dist["MEDIUM"] += len(evidence.samples)

    # 段落中的散文描述 → LOW
    prose_count = sum(1 for p in evidence.paragraphs if len(p.strip()) > 20)
    dist["LOW"] += prose_count

    return dist


# ---------- 非文档源反推（可选，默认关闭） ----------

def _infer_from_external(
    evidence: DocumentEvidence,
    enable: bool = False,
) -> dict[str, Any]:
    """非文档源反推，默认关闭。"""
    if not enable:
        return {"enabled": False, "candidates": []}
    # 此处为接口预留；实际反推需要外部数据源
    return {"enabled": True, "candidates": []}


# ---------- 主入口 ----------

def run_quality_gate(
    evidence: DocumentEvidence,
    *,
    normalizer_report: NormalizerReport | None = None,
    enable_inference: bool = False,
) -> GateReport:
    """执行文档质量门禁检查。

    纯规则引擎，不调用 LLM。
    """
    # 步骤 1：完整性门禁
    completeness = _check_completeness(evidence)

    # 步骤 2：多源冲突检测与仲裁
    conflicts = _detect_and_arbitrate(evidence)

    # 步骤 3：置信度分层
    confidence_dist = _assign_confidence(evidence)

    # 步骤 4（可选）：非文档源反推
    inference = _infer_from_external(evidence, enable=enable_inference)

    # 决定 action
    if not completeness["canProceed"]:
        action = "reject"
    elif conflicts["unresolved"] > 0:
        action = "human"
    else:
        action = "accept"

    # 合并 normalizer 的 unresolved
    unresolved_items = []
    if normalizer_report:
        unresolved_items.extend(normalizer_report.unresolved)

    return GateReport(
        completeness=completeness,
        conflicts=conflicts,
        confidence_distribution=confidence_dist,
        inference=inference,
        action=action,
    )
