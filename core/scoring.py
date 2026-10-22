"""Name-based accuracy scoring for code-value alignment results."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Set

from .dataio import InputData, load_json_data
from .mapping import load_alignment_artifact


def _name_key(value: Any) -> str:
    name = str(value or "").strip()
    name = name.replace("（", "(").replace("）", ")")
    name = re.sub(r"\([^()]*\)$", "", name)
    return re.sub(r"\s+", "", name)


def _detect_target_code_field(answers: Sequence[Dict[str, Any]]) -> str:
    preferred = ("sxcode", "cifcode", "target_code", "matched_code")
    keys = {key for item in answers for key in item.keys()}
    for key in preferred:
        if key in keys:
            return key
    candidates = [key for key in keys if key not in {"reqcode", "desc", "name"}]
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError("无法识别标准答案中的目标码字段")


def evaluate_alignment(
    ai_result: InputData,
    standard_answer: InputData,
    *,
    target_code_field: Optional[str] = None,
) -> Dict[str, Any]:
    """Score predictions by source name, never by the non-unique source code."""
    artifact = load_alignment_artifact(ai_result)
    loaded_answers = load_json_data(standard_answer)
    if not isinstance(loaded_answers, list) or not all(
        isinstance(item, dict) for item in loaded_answers
    ):
        raise ValueError("标准答案必须是 JSON 对象数组")

    code_field = target_code_field or _detect_target_code_field(loaded_answers)
    expected_by_name: Dict[str, Set[str]] = defaultdict(set)
    answer_names: Dict[str, str] = {}
    for item in loaded_answers:
        if "desc" not in item or code_field not in item:
            raise ValueError(f"标准答案项缺少 desc 或 {code_field}")
        key = _name_key(item["desc"])
        expected_by_name[key].add(str(item[code_field]).strip())
        answer_names[key] = str(item["desc"]).strip()

    predictions = artifact.get("results", [])
    prediction_by_name = {_name_key(item.get("src_name")): item for item in predictions}
    source_items = artifact.get("source_items")
    if isinstance(source_items, list):
        source_names = [
            (str(item.get("name", "")).strip(), _name_key(item.get("name")))
            for item in source_items
        ]
    else:
        source_names = [
            (str(item.get("src_name", "")).strip(), _name_key(item.get("src_name")))
            for item in predictions
        ]

    correct = 0
    wrong = 0
    missing = 0
    details: List[Dict[str, Any]] = []
    unscored: List[Dict[str, Any]] = []
    scored_keys: Set[str] = set()

    for source_name, key in source_names:
        if key not in expected_by_name:
            unscored.append({"src_name": source_name, "reason": "标准答案中无同名项"})
            continue
        scored_keys.add(key)
        prediction = prediction_by_name.get(key, {})
        ai_code = prediction.get("matched_code")
        expected_codes = sorted(expected_by_name[key])
        reason = str(prediction.get("reason", "模型未返回该源项"))

        if ai_code is None or str(ai_code).strip() == "":
            missing += 1
            details.append(
                {
                    "type": "漏配",
                    "src_name": source_name,
                    "ai_code": None,
                    "expected_code": ", ".join(expected_codes),
                    "ai_reason": reason,
                }
            )
        elif str(ai_code).strip() in expected_by_name[key]:
            correct += 1
        else:
            wrong += 1
            details.append(
                {
                    "type": "配错",
                    "src_name": source_name,
                    "ai_code": str(ai_code).strip(),
                    "expected_code": ", ".join(expected_codes),
                    "ai_reason": reason,
                }
            )

    total = correct + wrong + missing
    answer_without_source = [
        answer_names[key] for key in expected_by_name.keys() if key not in scored_keys
    ]
    return {
        "total": total,
        "correct": correct,
        "wrong": wrong,
        "missing": missing,
        "accuracy": correct / total if total else 0.0,
        "details": details,
        "unscored": unscored,
        "answer_without_source": answer_without_source,
        "target_code_field": code_field,
    }
