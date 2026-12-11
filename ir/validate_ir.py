"""Validate an interface-adapter IR against its schema and cross-group rules."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError

HERE = Path(__file__).resolve().parent
DEFAULT_SCHEMA = HERE / "interface-adapter-ir.schema.json"
DEFAULT_INSTANCE = HERE / "example-ir.json"

FORBIDDEN_CRYPTO_FIELDS = {
    "actualkey",
    "keymaterial",
    "keyvalue",
    "plaintextkey",
    "privatekey",
    "publickey",
    "rawkey",
    "secretvalue",
    "statickey",
}
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{32,}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{48,}={0,2}(?![A-Za-z0-9+/])"),
)
MAX_FIELD_NESTING_DEPTH = 6

#: 各对称算法允许的密钥字节数；生成期按此校验，避免运行期才抛 InvalidKeyException。
CIPHER_ALLOWED_KEY_BYTES = {
    "AES": (16, 24, 32),
    "TRIPLE_DES": (24,),
    "SM4": (16,),
}
#: JCE 下这些分组模式必须用 NoPadding。
NO_PADDING_MODES = frozenset({"GCM", "CFB", "OFB", "CTR"})
#: 需要 IV 的分组模式；ECB 不使用 IV。
IV_MODES = frozenset({"CBC", "GCM", "CFB", "OFB", "CTR"})
#: keyReferences 允许追加 purpose=IV 的方案族。
IV_DECLARING_SCHEMES = frozenset({"SYMMETRIC", "ENVELOPE"})


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def json_path(parts: Iterable[Any]) -> str:
    path = "$"
    for part in parts:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path


def duplicate_values(values: Sequence[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


def add_duplicates(
    errors: list[str], label: str, values: Sequence[str]
) -> None:
    duplicates = duplicate_values(values)
    if duplicates:
        errors.append(f"{label} 存在重复值: {', '.join(duplicates)}")


def exact_coverage(
    errors: list[str], label: str, expected: set[str], actual: Sequence[str]
) -> None:
    actual_set = set(actual)
    missing = sorted(expected - actual_set)
    unknown = sorted(actual_set - expected)
    if missing:
        errors.append(f"{label} 缺少交易: {', '.join(missing)}")
    if unknown:
        errors.append(f"{label} 引用了未知交易: {', '.join(unknown)}")
    add_duplicates(errors, f"{label}.transactionCode", actual)


def reference_key(reference: dict[str, str]) -> tuple[str, str]:
    return reference["referenceType"], reference["referenceName"]


def _check_crypto_matrix(
    policies: Sequence[dict[str, Any]], errors: list[str]
) -> None:
    """校验算法矩阵：密钥长度、模式与填充/IV 的合法组合。

    非法组合必须在 IR 阶段报错，否则生成期只能静默降级（例如把 CBC 当 ECB），
    上线后才表现为解密失败或密文不可互通。
    """
    for policy in policies:
        if not isinstance(policy, dict):
            continue
        scheme = str(policy.get("schemeId") or "").upper()
        if scheme in ("", "NONE"):
            continue
        label = f"cryptography.policies[{policy.get('transactionCode')}]"
        algorithms = policy.get("algorithms") or {}
        if not isinstance(algorithms, dict):
            algorithms = {}
        cipher = str(algorithms.get("payloadCipher") or "").upper()
        mode = str(algorithms.get("mode") or "").upper()
        padding = str(algorithms.get("padding") or "").upper()
        allowed_bytes = CIPHER_ALLOWED_KEY_BYTES.get(cipher)
        if allowed_bytes:
            allowed_text = "/".join(str(item) for item in allowed_bytes)
            key_length = policy.get("keyLengthBytes")
            if isinstance(key_length, int) and key_length not in allowed_bytes:
                errors.append(
                    f"{label} 的 keyLengthBytes={key_length} 与 {cipher} 不匹配，"
                    f"允许 {allowed_text} 字节"
                )
            session_binding = policy.get("sessionKey") or {}
            session_length = session_binding.get("lengthBytes")
            if isinstance(session_length, int) and session_length not in allowed_bytes:
                errors.append(
                    f"{label} 的 sessionKey.lengthBytes={session_length} 与 {cipher} "
                    f"不匹配，允许 {allowed_text} 字节"
                )
        if mode in NO_PADDING_MODES and padding in ("PKCS5", "PKCS7"):
            errors.append(f"{label} 的 {mode} 模式必须使用 NoPadding")
        iv_policy = str(policy.get("ivPolicy") or "").upper()
        if mode == "ECB" and iv_policy not in ("", "NONE"):
            errors.append(f"{label} 使用 ECB，不接受 ivPolicy={iv_policy}")
        if mode not in IV_MODES or scheme not in IV_DECLARING_SCHEMES:
            continue
        iv_references = [
            item
            for item in policy.get("keyReferences") or []
            if isinstance(item, dict)
            and str(item.get("purpose") or "").upper() == "IV"
        ]
        if iv_policy == "STATIC_REFERENCE" and not iv_references:
            errors.append(
                f"{label} 的 ivPolicy=STATIC_REFERENCE 必须在 keyReferences 中声明 purpose=IV"
            )
        if iv_policy in ("", "NONE"):
            errors.append(
                f"{label} 的 {mode} 模式缺少 IV 来源：请声明 "
                "ivPolicy=STATIC_REFERENCE（附 purpose=IV）或 RANDOM_PER_MESSAGE"
            )


def _field_names(fields: Sequence[dict[str, Any]]) -> Iterable[str]:
    for field in fields:
        yield field["name"]
        sub_fields = field.get("subFields")
        if isinstance(sub_fields, list):
            yield from _field_names(sub_fields)


def _field_dimensions(fields: Sequence[dict[str, Any]]) -> Iterable[str]:
    for field in fields:
        if "codeDimension" in field:
            yield field["codeDimension"]
        sub_fields = field.get("subFields")
        if isinstance(sub_fields, list):
            yield from _field_dimensions(sub_fields)


def _check_field_tree(
    fields: Sequence[dict[str, Any]],
    path: str,
    errors: list[str],
    depth: int = 0,
) -> None:
    names = [field.get("name") for field in fields if isinstance(field.get("name"), str)]
    add_duplicates(errors, f"{path}.name", names)
    for index, field in enumerate(fields):
        field_path = f"{path}[{index}]"
        sub_fields = field.get("subFields")
        if not sub_fields:
            continue
        if depth >= MAX_FIELD_NESTING_DEPTH:
            errors.append(
                f"{field_path}.subFields 嵌套层级超过上限 {MAX_FIELD_NESTING_DEPTH}"
            )
            continue
        target_type = field.get("type", {}).get("targetType")
        item_type = field.get("type", {}).get("itemType")
        if not (
            target_type == "OBJECT"
            or (target_type == "ARRAY" and item_type == "OBJECT")
        ):
            errors.append(
                f"{field_path} 声明了 subFields，但类型不是 OBJECT 或 ARRAY[OBJECT]"
            )
            continue
        _check_field_tree(sub_fields, f"{field_path}.subFields", errors, depth + 1)


def check_crypto_literals(value: Any, path: str, errors: list[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in FORBIDDEN_CRYPTO_FIELDS:
                errors.append(f"{path}.{key} 是禁止的密钥明文字段")
            check_crypto_literals(child, f"{path}.{key}", errors)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            check_crypto_literals(child, f"{path}[{index}]", errors)
    elif isinstance(value, str) and any(
        pattern.search(value) for pattern in SECRET_PATTERNS
    ):
        errors.append(f"{path} 疑似包含密钥或令牌明文")


def semantic_errors(ir: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    transactions = ir["transactions"]
    transaction_codes = [item["transactionCode"] for item in transactions]
    transaction_set = set(transaction_codes)
    transaction_by_code = {
        item["transactionCode"]: item for item in transactions
    }
    add_duplicates(errors, "transactions.transactionCode", transaction_codes)

    field_tables = ir["fieldTables"]
    exact_coverage(
        errors,
        "fieldTables",
        transaction_set,
        [item["transactionCode"] for item in field_tables],
    )
    internal_fields: dict[str, set[str]] = {}
    dimensions_used = set()
    for table in field_tables:
        transaction_code = table["transactionCode"]
        internal_fields[transaction_code] = set()
        for direction, fields in (
            ("request", table["requestFields"]),
            ("response", table["responseFields"]),
        ):
            names = [field["name"] for field in fields]
            add_duplicates(
                errors, f"fieldTables[{transaction_code}].{direction}Fields", names
            )
            _check_field_tree(
                fields, f"fieldTables[{transaction_code}].{direction}Fields", errors
            )
            internal_fields[transaction_code].update(
                f"{direction}.{name}" for name in _field_names(fields)
            )
            dimensions_used.update(_field_dimensions(fields))

    code_tables = ir["codeTables"]
    code_set_ids = [item["codeSetId"] for item in code_tables]
    add_duplicates(errors, "codeTables.codeSetId", code_set_ids)
    code_sets = {item["codeSetId"]: item for item in code_tables}
    known_dimensions = {item["dimensionName"] for item in code_tables}
    missing_dimensions = sorted(dimensions_used - known_dimensions)
    if missing_dimensions:
        errors.append(
            "字段引用了未定义的码值维度: " + ", ".join(missing_dimensions)
        )
    for table in code_tables:
        unknown = sorted(set(table["transactionCodes"]) - transaction_set)
        if unknown:
            errors.append(
                f"码表 {table['codeSetId']} 引用了未知交易: {', '.join(unknown)}"
            )
        add_duplicates(
            errors,
            f"codeTables[{table['codeSetId']}].values.code",
            [item["code"] for item in table["values"]],
        )

    communication_codes: list[str] = []
    add_duplicates(
        errors,
        "communications.communicationId",
        [item["communicationId"] for item in ir["communications"]],
    )
    for binding in ir["communications"]:
        for transaction_code in binding["transactionCodes"]:
            communication_codes.append(transaction_code)
            transaction = transaction_by_code.get(transaction_code)
            if transaction and transaction["entryType"] != binding["entryType"]:
                errors.append(
                    f"交易 {transaction_code} 的交易清单入口与通讯入口不一致"
                )
    exact_coverage(errors, "communications", transaction_set, communication_codes)

    crypto_policies = ir["cryptography"]["policies"]
    exact_coverage(
        errors,
        "cryptography.policies",
        transaction_set,
        [item["transactionCode"] for item in crypto_policies],
    )

    decisions = ir["generationDecisions"]
    artifacts = decisions["artifactNames"]
    exact_coverage(
        errors,
        "generationDecisions.artifactNames",
        transaction_set,
        [item["transactionCode"] for item in artifacts],
    )
    artifact_by_transaction = {
        item["transactionCode"]: item for item in artifacts
    }
    exact_coverage(
        errors,
        "generationDecisions.businessStubs",
        transaction_set,
        [item["transactionCode"] for item in decisions["businessStubs"]],
    )
    exact_coverage(
        errors,
        "generationDecisions.persistencePlans",
        transaction_set,
        [item["transactionCode"] for item in decisions["persistencePlans"]],
    )
    for stub in decisions["businessStubs"]:
        artifact = artifact_by_transaction.get(stub["transactionCode"])
        if artifact and stub["className"] != artifact["managerClassName"]:
            errors.append(
                f"业务桩 {stub['stubId']} 不在该交易的 managerClassName 中"
            )

    seams = decisions["adaptationSeams"]
    add_duplicates(errors, "adaptationSeams.seamId", [s["seamId"] for s in seams])
    for seam in seams:
        transaction_code = seam["transactionCode"]
        if transaction_code not in transaction_set:
            errors.append(f"适配 seam {seam['seamId']} 引用了未知交易")
            continue
        for field_key in ("sourceField", "targetField"):
            field_reference = seam[field_key]
            if field_reference.startswith(("request.", "response.")) and (
                field_reference not in internal_fields.get(transaction_code, set())
            ):
                errors.append(
                    f"适配 seam {seam['seamId']} 引用了不存在的字段 {field_reference}"
                )
        if seam["kind"] == "CODE_MAPPING":
            source = code_sets.get(seam["sourceCodeSetId"])
            target = code_sets.get(seam["targetCodeSetId"])
            if source is None or target is None:
                errors.append(f"码值 seam {seam['seamId']} 引用了不存在的码表")
                continue
            if source["codeSetRole"] != "SOURCE" or target["codeSetRole"] != "TARGET":
                errors.append(f"码值 seam {seam['seamId']} 的源/目标码表角色错误")
            if {
                source["dimensionName"],
                target["dimensionName"],
                seam["dimensionName"],
            } != {seam["dimensionName"]}:
                errors.append(f"码值 seam {seam['seamId']} 的维度不一致")
            source_codes = {item["code"] for item in source["values"]}
            target_codes = {item["code"] for item in target["values"]}
            add_duplicates(
                errors,
                f"adaptationSeams[{seam['seamId']}].mappings.sourceCode",
                [item["sourceCode"] for item in seam["mappings"]],
            )
            for mapping in seam["mappings"]:
                if mapping["sourceCode"] not in source_codes:
                    errors.append(
                        f"码值 seam {seam['seamId']} 缺少源码 {mapping['sourceCode']}"
                    )
                if mapping["targetCode"] not in target_codes:
                    errors.append(
                        f"码值 seam {seam['seamId']} 缺少目标码 {mapping['targetCode']}"
                    )

    profile_items = decisions["regionProfileItems"]
    add_duplicates(
        errors,
        "regionProfileItems.itemName",
        [item["itemName"] for item in profile_items],
    )
    profile_by_reference = {
        reference_key(item["reference"]): item for item in profile_items
    }
    if len(profile_by_reference) != len(profile_items):
        errors.append("regionProfileItems.reference 存在重复引用")
    for item in profile_items:
        unknown = sorted(set(item["appliesToTransactions"]) - transaction_set)
        if unknown:
            errors.append(
                f"地区档案项 {item['itemName']} 引用了未知交易: {', '.join(unknown)}"
            )

    active_crypto_policies = [
        policy
        for policy in crypto_policies
        if str(policy.get("schemeId") or "").upper() not in ("", "NONE")
    ]
    referenced_config = []
    if active_crypto_policies:
        referenced_config.append(
            (
                "cryptography.globalSwitchReference",
                ir["cryptography"]["globalSwitchReference"],
                False,
            )
        )
    for policy in active_crypto_policies:
        referenced_config.append(
            (f"cryptography.policies[{policy['transactionCode']}].enabledReference",
             policy["enabledReference"], False)
        )
        referenced_config.extend(
            (
                f"cryptography.policies[{policy['transactionCode']}].keyReferences[{key_ref['purpose']}]",
                key_ref["reference"],
                True,
            )
            for key_ref in policy["keyReferences"]
        )
        deferred_settings = (
            ("algorithms.mode", policy["algorithms"]["mode"]),
            ("ciphertextEncoding", policy["ciphertextEncoding"]),
            ("sessionKey.lengthBytes", policy.get("sessionKey", {}).get("lengthBytes")),
        )
        referenced_config.extend(
            (
                f"cryptography.policies[{policy['transactionCode']}].{field_name}",
                reference,
                False,
            )
            for field_name, reference in deferred_settings
            if isinstance(reference, dict)
        )
    for label, reference, must_be_sensitive in referenced_config:
        profile_item = profile_by_reference.get(reference_key(reference))
        if profile_item is None:
            errors.append(f"{label} 未在 regionProfileItems 中声明")
        elif must_be_sensitive and not profile_item["sensitive"]:
            errors.append(f"{label} 对应的地区档案项必须标记 sensitive=true")

    project = decisions["project"]
    prefix = project["modulePrefix"]
    expected_modules = {
        "api": f"{prefix}-service-api",
        "db": f"{prefix}-db",
        "impl": f"{prefix}-service-impl",
    }
    if project["modules"] != expected_modules:
        errors.append("project.modules 必须与 modulePrefix 的三模块命名一致")

    _check_crypto_matrix(crypto_policies, errors)
    check_crypto_literals(ir["cryptography"], "$.cryptography", errors)
    return errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="使用 JSON Schema 和跨分组规则校验接口适配 IR"
    )
    parser.add_argument(
        "instance",
        nargs="?",
        type=Path,
        default=DEFAULT_INSTANCE,
        help=f"待校验 IR，默认 {DEFAULT_INSTANCE.name}",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=DEFAULT_SCHEMA,
        help=f"JSON Schema，默认 {DEFAULT_SCHEMA.name}",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        schema = load_json(args.schema)
        instance = load_json(args.instance)
        Draft202012Validator.check_schema(schema)
    except (OSError, json.JSONDecodeError, SchemaError) as error:
        print(f"无法读取或解析 schema/IR: {error}", file=sys.stderr)
        return 2

    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    schema_failures = [
        (json_path(error.absolute_path), error.message)
        for error in validator.iter_errors(instance)
    ]
    schema_failures.sort(key=lambda item: item[0])
    failures = [f"{path}: {message}" for path, message in schema_failures]
    if not schema_failures:
        failures.extend(semantic_errors(instance))

    if failures:
        print(f"IR 校验失败，共 {len(failures)} 项:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print(
        "IR 校验通过: "
        f"{args.instance.name} 符合 Draft 2020-12 schema 和跨分组约束"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
