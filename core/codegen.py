"""Code-generation workflows and deterministic Java templates.

``extract_dto_fields`` 与 ``generate_dto_from_document`` 是早期“单表生成 DTO”
链路（legacy），只服务于旧版单表页面与回归测试，已不在 IR 流水线主链路上；
主链路的字段抽取与类型归一化由 ``ir_pipeline`` 完成。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from .dataio import InputData
from .docparse import (
    FIELD_TABLE,
    DocumentParseResult,
    DocxInput,
    ParsedTable,
    parse_docx,
)
from .llm import LLMResponse, call_chat_completion, parse_llm_content
from .mapping import load_alignment_artifact

JAVA_KEYWORDS = {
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
}

CRYPTO_INTEGRATION_TODO = (
    "加解密对接代码生成待接入——需要真实报文样例作测试台，资料到位后实现。"
    "目标是从加解密规范生成调用编排代码，并用真实明文↔密文样例验证。"
)


@dataclass(frozen=True)
class JavaEnumGeneration:
    """Generated Java source plus counts useful to UI and plugin callers."""

    code: str
    class_name: str
    constant_prefix: str
    confidence_threshold: float
    included_count: int
    pending_count: int


@dataclass(frozen=True)
class DtoField:
    name: str
    desc: str
    type: str
    required: bool
    note: str

    def as_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "desc": self.desc,
            "type": self.type,
            "required": self.required,
            "note": self.note,
        }


@dataclass(frozen=True)
class FieldExtractionResult:
    fields: List[DtoField]
    raw_response: str
    cleaned_response: str
    parse_error: Optional[str]
    warnings: List[str]


@dataclass(frozen=True)
class JavaDtoGeneration:
    code: str
    class_name: str
    fields: List[DtoField]
    imports: List[str]


@dataclass(frozen=True)
class StructureValidation:
    passed: bool
    total: int
    matched: int
    pass_rate: float
    unmatched_sample_fields: List[str]
    dto_fields_not_in_sample: List[str]


@dataclass(frozen=True)
class DtoDocumentGeneration:
    status: str
    document: DocumentParseResult
    table: ParsedTable
    extraction: FieldExtractionResult
    dto: Optional[JavaDtoGeneration]
    validation: Optional[StructureValidation]


@dataclass(frozen=True)
class CryptoIntegrationGeneration:
    """Stable placeholder result for the future encryption integration module."""

    status: str
    code: str
    message: str


def generate_crypto_integration_code(
    specification: Optional[str] = None,
    *,
    plaintext_sample: Optional[str] = None,
    ciphertext_sample: Optional[str] = None,
    class_name: Optional[str] = None,
) -> CryptoIntegrationGeneration:
    """Reserve the public API for encryption integration code generation."""
    # TODO: Parse the real encryption specification, render orchestration code,
    # and verify it against paired plaintext/ciphertext samples when supplied.
    _ = (specification, plaintext_sample, ciphertext_sample, class_name)
    return CryptoIntegrationGeneration(
        status="pending",
        code="",
        message=CRYPTO_INTEGRATION_TODO,
    )


def _validate_java_identifier(value: str, label: str) -> str:
    identifier = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", identifier):
        raise ValueError(f"{label}必须是合法的 Java 标识符")
    if identifier in JAVA_KEYWORDS:
        raise ValueError(f"{label}不能使用 Java 关键字：{identifier}")
    return identifier


def _constant_suffix(source_code: str) -> str:
    suffix = re.sub(r"[^A-Za-z0-9_$]+", "_", source_code.strip()).strip("_")
    return suffix.upper() or "ITEM"


def _unique_constant_name(prefix: str, source_code: str, used_names: Set[str]) -> str:
    base_name = f"{prefix}_{_constant_suffix(source_code)}"
    name = base_name
    number = 2
    while name in used_names:
        name = f"{base_name}_{number}"
        number += 1
    used_names.add(name)
    return name


def _java_string(value: object) -> str:
    text = str(value)
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _confidence(value: object) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def generate_java_enum(
    alignment_result: InputData,
    *,
    class_name: str,
    constant_prefix: str,
    confidence_threshold: float = 0.8,
) -> JavaEnumGeneration:
    """Generate a Lombok Java enum from a persisted alignment result."""
    resolved_class_name = _validate_java_identifier(class_name, "枚举类名")
    resolved_prefix = _validate_java_identifier(constant_prefix, "枚举名（常量前缀）")
    try:
        threshold = float(confidence_threshold)
    except (TypeError, ValueError) as error:
        raise ValueError("置信度阈值必须是 0 到 1 之间的数字") from error
    if not 0 <= threshold <= 1:
        raise ValueError("置信度阈值必须在 0 到 1 之间")

    artifact = load_alignment_artifact(alignment_result)
    results = artifact.get("results", [])
    if not results:
        raise ValueError("对齐结果为空，无法生成 Java 枚举")

    used_names: Set[str] = set()
    included: List[Dict[str, object]] = []
    pending: List[Dict[str, object]] = []

    for index, item in enumerate(results):
        if not isinstance(item, dict):
            raise ValueError(f"对齐结果第 {index + 1} 项不是对象")
        source_code = str(item.get("src_code", "")).strip()
        source_name = str(item.get("src_name", "")).strip()
        if not source_code or not source_name:
            raise ValueError(f"对齐结果第 {index + 1} 项缺少 src_code 或 src_name")

        matched_code = item.get("matched_code")
        if matched_code is not None:
            matched_code = str(matched_code).strip() or None
        confidence = _confidence(item.get("confidence"))
        entry = {
            "constant_name": _unique_constant_name(
                resolved_prefix, source_code, used_names
            ),
            "source_code": source_code,
            "target_code": matched_code,
            "source_name": source_name,
            "confidence": confidence,
            "reason": str(item.get("reason", "")).strip(),
        }
        if matched_code is not None and confidence > threshold:
            included.append(entry)
        else:
            pending.append(entry)

    lines = [
        "import lombok.AllArgsConstructor;",
        "import lombok.Getter;",
        "",
        "@Getter",
        "@AllArgsConstructor",
        f"public enum {resolved_class_name} {{",
    ]
    if included:
        for index, entry in enumerate(included):
            delimiter = ";" if index == len(included) - 1 else ","
            lines.append(
                "    "
                f"{entry['constant_name']}({_java_string(entry['source_code'])}, "
                f"{_java_string(entry['target_code'])}, "
                f"{_java_string(entry['source_name'])}){delimiter}"
            )
    else:
        lines.append("    ;")

    if pending:
        lines.extend(["", "    // 以下条目未进入枚举，待人工确认"])
        for entry in pending:
            if entry["target_code"] is None:
                pending_reason = f"无目标码，置信度 {entry['confidence']:.2f}"
                target_literal = "null"
            else:
                pending_reason = (
                    f"置信度 {entry['confidence']:.2f}，需高于阈值 {threshold:.2f}"
                )
                target_literal = _java_string(entry["target_code"])
            lines.append(f"    // 待人工确认：{pending_reason}")
            if entry["reason"]:
                reason = str(entry["reason"]).replace("\r", " ").replace("\n", " ")
                lines.append(f"    // AI 理由：{reason}")
            lines.append(
                "    // "
                f"{entry['constant_name']}({_java_string(entry['source_code'])}, "
                f"{target_literal}, {_java_string(entry['source_name'])})"
            )

    lines.extend(
        [
            "",
            "    private final String sourceCode;",
            "    private final String targetCode;",
            "    private final String description;",
            "}",
        ]
    )
    return JavaEnumGeneration(
        code="\n".join(lines) + "\n",
        class_name=resolved_class_name,
        constant_prefix=resolved_prefix,
        confidence_threshold=threshold,
        included_count=len(included),
        pending_count=len(pending),
    )


def _field_name_from_document(value: object) -> str:
    name = str(value or "").strip()
    return re.sub(r"^[^A-Za-z_$]+", "", name)


def _field_table_source_names(table: ParsedTable) -> List[str]:
    try:
        name_index = table.headers.index("字段名称")
    except ValueError as error:
        raise ValueError("字段定义表缺少“字段名称”列") from error
    return [
        _field_name_from_document(row[name_index])
        for row in table.rows
        if name_index < len(row) and _field_name_from_document(row[name_index])
    ]


def _field_extraction_messages(table: ParsedTable) -> List[Dict[str, str]]:
    system_prompt = """你是接口文档字段抽取器。请把字段定义表逐行抽取为结构化字段。
必须遵守：
1. 只输出一个 JSON 数组，不要 Markdown，不要解释。
2. 每项严格包含 name、desc、type、required、note 五个键。
3. name 必须保持文档中的原始大小写，不得翻译、改驼峰或改成小写。
4. 仅用于层级展示的前导省略号要移除，例如“……DATA”输出为“DATA”。
5. desc、type、note 忠实保留文档含义；没有内容时输出空字符串。
6. required 只能是 JSON 布尔值；M、是、必填映射为 true，空白映射为 false。
7. 每个数据行恰好输出一次，保持原始行顺序。"""
    user_prompt = json.dumps(
        {
            "table_title": table.title,
            "headers": table.headers,
            "rows": table.records(),
        },
        ensure_ascii=False,
        indent=2,
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _as_llm_response(value: Any) -> LLMResponse:
    if isinstance(value, LLMResponse):
        return value
    if isinstance(value, str):
        return parse_llm_content(value)
    if isinstance(value, (list, dict)):
        rendered = json.dumps(value, ensure_ascii=False)
        return LLMResponse(raw_content=rendered, content=rendered, data=value)
    raise TypeError("LLM 调用函数必须返回 LLMResponse、JSON 文本、list 或 dict")


def _required_value(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {
        "m",
        "true",
        "yes",
        "y",
        "是",
        "必填",
        "required",
    }


def extract_dto_fields(
    table: ParsedTable,
    *,
    llm_callable: Callable[..., Any] = call_chat_completion,
) -> FieldExtractionResult:
    """Use the configured LLM to extract one recognized field-definition table.

    Legacy: kept for the old single-table DTO page and its tests; the IR
    pipeline (``ir_pipeline.extractor``) owns field extraction on the main
    path.
    """
    if table.kind != FIELD_TABLE:
        raise ValueError("只能从字段定义表抽取 DTO 字段")
    response = _as_llm_response(llm_callable(_field_extraction_messages(table)))
    if response.parse_error:
        return FieldExtractionResult(
            fields=[],
            raw_response=response.raw_content,
            cleaned_response=response.content,
            parse_error=response.parse_error,
            warnings=[],
        )

    payload = response.data
    if isinstance(payload, dict):
        payload = payload.get("fields")
    if not isinstance(payload, list):
        return FieldExtractionResult(
            fields=[],
            raw_response=response.raw_content,
            cleaned_response=response.content,
            parse_error="模型 JSON 顶层不是字段数组",
            warnings=[],
        )

    source_names = _field_table_source_names(table)
    source_by_fold = {name.casefold(): name for name in source_names}
    fields: List[DtoField] = []
    warnings: List[str] = []
    used_names: Set[str] = set()
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            return FieldExtractionResult(
                fields=[],
                raw_response=response.raw_content,
                cleaned_response=response.content,
                parse_error=f"模型第 {index + 1} 项不是对象",
                warnings=warnings,
            )
        missing_keys = {
            key
            for key in ("name", "desc", "type", "required", "note")
            if key not in item
        }
        if missing_keys:
            return FieldExtractionResult(
                fields=[],
                raw_response=response.raw_content,
                cleaned_response=response.content,
                parse_error=(
                    f"模型第 {index + 1} 项缺少字段：{', '.join(sorted(missing_keys))}"
                ),
                warnings=warnings,
            )

        returned_name = _field_name_from_document(item["name"])
        canonical_name = source_by_fold.get(returned_name.casefold())
        if canonical_name is None:
            return FieldExtractionResult(
                fields=[],
                raw_response=response.raw_content,
                cleaned_response=response.content,
                parse_error=f"模型返回了文档中不存在的字段名：{returned_name}",
                warnings=warnings,
            )
        if returned_name != canonical_name:
            warnings.append(
                f"字段 {returned_name} 已恢复为文档原始大小写 {canonical_name}"
            )
        if canonical_name in used_names:
            return FieldExtractionResult(
                fields=[],
                raw_response=response.raw_content,
                cleaned_response=response.content,
                parse_error=f"模型重复返回字段：{canonical_name}",
                warnings=warnings,
            )
        used_names.add(canonical_name)
        fields.append(
            DtoField(
                name=canonical_name,
                desc=str(item["desc"] or "").strip(),
                type=str(item["type"] or "").strip(),
                required=_required_value(item["required"]),
                note=str(item["note"] or "").strip(),
            )
        )

    missing_names = [name for name in source_names if name not in used_names]
    if missing_names:
        warnings.append("模型漏掉字段：" + ", ".join(missing_names))
    return FieldExtractionResult(
        fields=fields,
        raw_response=response.raw_content,
        cleaned_response=response.content,
        parse_error=None,
        warnings=warnings,
    )


def _java_type(document_type: str) -> Tuple[str, Optional[int], Optional[str]]:
    normalized = document_type.strip().replace("（", "(").replace("）", ")")
    char_match = re.match(
        r"^(?:char|varchar|string)\s*(?:\(\s*(\d+)\s*\))?$",
        normalized,
        flags=re.IGNORECASE,
    )
    if char_match:
        length = int(char_match.group(1)) if char_match.group(1) else None
        return "String", length, None
    if re.match(r"^(?:number|numeric|decimal)", normalized, flags=re.IGNORECASE):
        return "BigDecimal", None, "java.math.BigDecimal"
    if re.match(r"^(?:datetime|timestamp)", normalized, flags=re.IGNORECASE):
        return "LocalDateTime", None, "java.time.LocalDateTime"
    if re.match(r"^date$", normalized, flags=re.IGNORECASE):
        return "LocalDate", None, "java.time.LocalDate"
    if re.match(r"^(?:int|integer)$", normalized, flags=re.IGNORECASE):
        return "Integer", None, None
    if re.match(r"^long$", normalized, flags=re.IGNORECASE):
        return "Long", None, None
    if re.match(r"^boolean$", normalized, flags=re.IGNORECASE):
        return "Boolean", None, None
    return "String", None, None


def _as_dto_field(value: Union[DtoField, Dict[str, object]]) -> DtoField:
    if isinstance(value, DtoField):
        return value
    if not isinstance(value, dict):
        raise TypeError("DTO 字段必须是 DtoField 或对象")
    return DtoField(
        name=str(value.get("name", "")).strip(),
        desc=str(value.get("desc", "")).strip(),
        type=str(value.get("type", "")).strip(),
        required=_required_value(value.get("required")),
        note=str(value.get("note", "")).strip(),
    )


def _javadoc_text(value: str) -> str:
    return " ".join(str(value or "").replace("*/", "* /").split())


def generate_java_dto(
    fields: Sequence[Union[DtoField, Dict[str, object]]], *, class_name: str
) -> JavaDtoGeneration:
    """Render a Lombok DTO without using an LLM."""
    resolved_class_name = _validate_java_identifier(class_name, "DTO 类名")
    normalized_fields = [_as_dto_field(field) for field in fields]
    if not normalized_fields:
        raise ValueError("字段列表为空，无法生成 Java DTO")

    rendered_fields: List[Tuple[DtoField, str, Optional[int]]] = []
    imports: Set[str] = {"lombok.Data"}
    used_names: Set[str] = set()
    for field in normalized_fields:
        name = _validate_java_identifier(field.name, "字段名")
        if name in used_names:
            raise ValueError(f"字段名重复：{name}")
        used_names.add(name)
        java_type, length, required_import = _java_type(field.type)
        if required_import:
            imports.add(required_import)
        rendered_fields.append((field, java_type, length))

    lines = [*(f"import {name};" for name in sorted(imports)), "", "@Data"]
    lines.append(f"public class {resolved_class_name} {{")
    for field, java_type, length in rendered_fields:
        description = _javadoc_text(field.desc) or field.name
        document_type = _javadoc_text(field.type) or "未说明"
        note = _javadoc_text(field.note) or "无"
        lines.extend(
            [
                "",
                "    /**",
                f"     * {description}",
                f"     * <p>文档类型：{document_type}</p>",
                f"     * <p>是否必填：{'是' if field.required else '否'}</p>",
            ]
        )
        if length is not None:
            lines.append(f"     * <p>长度：{length}</p>")
        lines.extend(
            [
                f"     * <p>备注：{note}</p>",
                "     */",
                f"    private {java_type} {field.name};",
            ]
        )
    lines.extend(["}", ""])
    return JavaDtoGeneration(
        code="\n".join(lines),
        class_name=resolved_class_name,
        fields=normalized_fields,
        imports=sorted(imports),
    )


def validate_dto_structure(
    fields: Sequence[Union[DtoField, Dict[str, object]]],
    sample_field_names: Sequence[str],
) -> StructureValidation:
    """Simulate JSON property binding by comparing case-sensitive field names."""
    normalized_fields = [_as_dto_field(field) for field in fields]
    dto_names = [field.name for field in normalized_fields if field.name]
    sample_names: List[str] = []
    for name in sample_field_names:
        normalized = str(name).strip()
        if normalized and normalized not in sample_names:
            sample_names.append(normalized)

    dto_name_set = set(dto_names)
    sample_name_set = set(sample_names)
    matched = [name for name in sample_names if name in dto_name_set]
    unmatched = [name for name in sample_names if name not in dto_name_set]
    total = len(sample_names)
    return StructureValidation(
        passed=total > 0 and not unmatched,
        total=total,
        matched=len(matched),
        pass_rate=len(matched) / total if total else 0.0,
        unmatched_sample_fields=unmatched,
        dto_fields_not_in_sample=[
            name for name in dto_names if name not in sample_name_set
        ],
    )


def generate_dto_from_document(
    document: DocxInput,
    *,
    table_index: int,
    class_name: str,
    llm_callable: Callable[..., Any] = call_chat_completion,
) -> DtoDocumentGeneration:
    """Run document parsing, one-table extraction, DTO rendering, and validation.

    Legacy single-table entry point (see module docstring); the IR pipeline is
    the main path for protocol documents.
    """
    resolved_class_name = _validate_java_identifier(class_name, "DTO 类名")
    parsed = parse_docx(document)
    table = parsed.table_by_index(int(table_index))
    if table.kind != FIELD_TABLE:
        raise ValueError("请选择字段定义表生成 DTO")
    extraction = extract_dto_fields(table, llm_callable=llm_callable)
    if extraction.parse_error:
        return DtoDocumentGeneration(
            status="parse_error",
            document=parsed,
            table=table,
            extraction=extraction,
            dto=None,
            validation=None,
        )
    dto = generate_java_dto(extraction.fields, class_name=resolved_class_name)
    validation = validate_dto_structure(extraction.fields, table.sample_field_names)
    return DtoDocumentGeneration(
        status="ok",
        document=parsed,
        table=table,
        extraction=extraction,
        dto=dto,
        validation=validation,
    )
