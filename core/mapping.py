"""Semantic code-value alignment engine."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from .dataio import InputData, load_json_data, write_json
from .llm import (
    LLMResponse,
    call_chat_completion,
    get_configured_model,
    parse_llm_content,
)

AlignmentItem = Dict[str, Any]

#: 码值映射提示词版本号，写入产物便于回溯“哪版提示词产出了这份结果”。
MAPPING_PROMPT_VERSION = "2026-12-03.1"


def _normalize_items(value: InputData, label: str) -> List[Dict[str, str]]:
    loaded = load_json_data(value)
    if not isinstance(loaded, list):
        raise ValueError(f"{label}必须是 JSON 数组")

    normalized: List[Dict[str, str]] = []
    for index, item in enumerate(loaded):
        if not isinstance(item, dict) or "code" not in item or "name" not in item:
            raise ValueError(f"{label}第 {index + 1} 项缺少 code 或 name")
        code = str(item["code"]).strip()
        name = str(item["name"]).strip()
        if not code or not name:
            raise ValueError(f"{label}第 {index + 1} 项的 code/name 不能为空")
        normalized.append({"code": code, "name": name})
    return normalized


def _lexical_score(source_name: str, target_name: str) -> float:
    source_chars = set(source_name)
    target_chars = set(target_name)
    overlap = len(source_chars & target_chars) / max(
        1, len(source_chars | target_chars)
    )
    containment = (
        1.0 if source_name in target_name or target_name in source_name else 0.0
    )
    sequence = SequenceMatcher(None, source_name, target_name).ratio()
    return 0.50 * sequence + 0.35 * overlap + 0.15 * containment


def recall_candidates(
    source_item: Dict[str, str],
    target_items: Sequence[Dict[str, str]],
    max_candidates: int = 20,
) -> List[Dict[str, str]]:
    """Recall name-similar candidates before the LLM makes the final judgment."""
    ranked = sorted(
        target_items,
        key=lambda item: _lexical_score(source_item["name"], item["name"]),
        reverse=True,
    )
    return list(ranked[: max(1, max_candidates)])


def _build_messages(
    source_items: Sequence[Dict[str, str]],
    target_items: Sequence[Dict[str, str]],
    max_candidates: int,
) -> List[Dict[str, str]]:
    tasks = []
    for source in source_items:
        tasks.append(
            {
                "source": source,
                "candidates": recall_candidates(source, target_items, max_candidates),
            }
        )

    system_prompt = """你是接口码值语义映射专家。
请逐个判断源项在候选目标项中的语义对应关系。
必须遵守：
1. 只按名称含义判断，绝不能按 code、数组顺序或位置猜测。
2. 目标码必须按当前目标子集中给出的名称解释。如果 code 是“业务子集+码”的复合键，不得混入其他子集中的同码含义。
3. 只有语义确实对应才匹配；没有对应项或拿不准时 matched_code 必须为 null，禁止硬配，reason 需明确标注“无对应”。
4. confidence 是 0 到 1 的数字；reason 用简洁中文说明名称语义依据或无法匹配的原因。
5. 只能返回一个 JSON 对象，顶层结构必须是 {"results": [...]}，不要 Markdown，不要解释。
   每项严格包含：src_code、src_name、matched_code、confidence、reason。
6. src_code 和 src_name 必须原样返回，且每个源项恰好返回一次。"""
    user_prompt = "请完成以下映射任务：\n" + json.dumps(
        tasks, ensure_ascii=False, indent=2
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _coerce_llm_response(value: Any) -> LLMResponse:
    if isinstance(value, LLMResponse):
        return value
    if isinstance(value, str):
        return parse_llm_content(value)
    if isinstance(value, (list, dict)):
        rendered = json.dumps(value, ensure_ascii=False)
        return LLMResponse(raw_content=rendered, content=rendered, data=value)
    raise TypeError("LLM 调用函数必须返回 LLMResponse、JSON 文本、list 或 dict")


def _result_array(data: Any) -> Optional[List[Any]]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return data["results"]
    return None


def _normalize_results(
    source_items: Sequence[Dict[str, str]], data: Any
) -> Tuple[List[AlignmentItem], List[str]]:
    returned = _result_array(data)
    if returned is None:
        return [], [
            '模型 JSON 顶层必须是 {"results": [...]}（兼容旧的裸数组格式）'
        ]

    by_identity: Dict[Tuple[str, str], Dict[str, Any]] = {}
    warnings: List[str] = []
    for item in returned:
        if not isinstance(item, dict):
            warnings.append("模型返回中存在非对象项，已忽略")
            continue
        identity = (str(item.get("src_code", "")), str(item.get("src_name", "")))
        if identity in by_identity:
            warnings.append(f"模型重复返回源项 {identity[1]}，仅保留第一条")
            continue
        by_identity[identity] = item

    results: List[AlignmentItem] = []
    for source in source_items:
        identity = (source["code"], source["name"])
        item = by_identity.get(identity)
        if item is None:
            results.append(
                {
                    "src_code": source["code"],
                    "src_name": source["name"],
                    "matched_code": None,
                    "confidence": 0.0,
                    "reason": "模型未返回该源项",
                }
            )
            warnings.append(f"模型漏掉源项：{source['name']}")
            continue

        matched_code = item.get("matched_code")
        if matched_code is not None:
            matched_code = str(matched_code).strip() or None
        reason = str(item.get("reason", "")).strip()
        if matched_code is None and "无对应" not in reason:
            reason = f"无对应：{reason}" if reason else "无对应"
        try:
            confidence = float(item.get("confidence", 0))
            confidence = max(0.0, min(1.0, confidence))
        except (TypeError, ValueError):
            confidence = 0.0
            warnings.append(f"{source['name']} 的 confidence 无效，已设为 0")
        results.append(
            {
                "src_code": source["code"],
                "src_name": source["name"],
                "matched_code": matched_code,
                "confidence": confidence,
                "reason": reason,
            }
        )
    return results, warnings


def align_code_values(
    source: InputData,
    target: InputData,
    *,
    output_path: Optional[Union[str, Path]] = "ai_result.json",
    max_candidates: int = 20,
    llm_callable: Callable[..., Any] = call_chat_completion,
) -> Dict[str, Any]:
    """Run candidate recall plus LLM judgment and persist an auditable artifact."""
    source_items = _normalize_items(source, "源侧码值表")
    target_items = _normalize_items(target, "目标侧码值表")
    messages = _build_messages(source_items, target_items, max_candidates)
    response = _coerce_llm_response(llm_callable(messages))

    results: List[AlignmentItem] = []
    warnings: List[str] = []
    parse_error = response.parse_error
    if parse_error is None:
        results, warnings = _normalize_results(source_items, response.data)
        if not results:
            parse_error = warnings[0] if warnings else "模型结果为空"

    artifact: Dict[str, Any] = {
        "schema_version": 1,
        "prompt_version": MAPPING_PROMPT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": get_configured_model(),
        "status": "parse_error" if parse_error else "ok",
        "source_items": source_items,
        "target_items": target_items,
        "results": results,
        "raw_response": response.raw_content,
        "cleaned_response": response.content,
        "parse_error": parse_error,
        "warnings": warnings,
    }
    if output_path is not None:
        artifact["output_path"] = str(Path(output_path))
        write_json(output_path, artifact)
    return artifact


def load_alignment_artifact(value: InputData) -> Dict[str, Any]:
    loaded = load_json_data(value)
    if isinstance(loaded, list):
        return {"schema_version": 0, "status": "ok", "results": loaded}
    if not isinstance(loaded, dict) or not isinstance(loaded.get("results"), list):
        raise ValueError("AI 结果必须是结果数组或包含 results 数组的对象")
    return loaded
