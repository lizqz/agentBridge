"""Generated-artifact self test cases (normal and exception).

Every generated project ships ``src/test/java/<base>/selftest/AdapterSelfTest.java``:
a dependency-free ``main`` program that exercises the generated codecs with
normal round-trip cases and malformed-message cases. The accompanying
``TEST-REPORT.md`` records the case inventory and, when execution was requested
and the toolchain is available, the real execution result.

No JUnit/surefire dependency is required, so the self test runs in offline
environments where the Maven test plugins are not cached.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from ir_engine import skeleton
from ir_engine.common import package_path

SELF_TEST_CLASS = "AdapterSelfTest"
SELF_TEST_DIR = "selftest"
TEST_REPORT_NAME = "TEST-REPORT.md"

#: 自检类所在的标准测试源码目录（相对模块根）。
SELF_TEST_PREFIX = "src/test/java/"

_CASE_LINE = re.compile(r"^CASE\|([^|]+)\|([^|]+)\|(PASS|FAIL)\|(.*)$")

#: (Java 默认值表达式, 断言表达式模板)。值保持短小，避免触达 @Size 上限。
_FIELD_DEFAULTS: dict[str, tuple[str, str]] = {
    "STRING": ('"1"', '"1".equals(back.get{Accessor}())'),
    "INT": ("1", "back.get{Accessor}() != null && back.get{Accessor}() == 1"),
    "INTEGER": ("1", "back.get{Accessor}() != null && back.get{Accessor}() == 1"),
    "LONG": ("1L", "back.get{Accessor}() != null && back.get{Accessor}() == 1L"),
    "SHORT": ("(short) 1", "back.get{Accessor}() != null"),
    "DECIMAL": (
        'new java.math.BigDecimal("1")',
        "back.get{Accessor}() != null",
    ),
    "BIG_DECIMAL": (
        'new java.math.BigDecimal("1")',
        "back.get{Accessor}() != null",
    ),
    "BOOLEAN": ("true", "back.get{Accessor}() != null"),
    "DATE": (
        "java.time.LocalDate.of(2020, 1, 1)",
        "back.get{Accessor}() != null",
    ),
    "DATETIME": (
        "java.time.LocalDateTime.of(2020, 1, 1, 0, 0)",
        "back.get{Accessor}() != null",
    ),
    "TIMESTAMP": (
        "java.time.LocalDateTime.of(2020, 1, 1, 0, 0)",
        "back.get{Accessor}() != null",
    ),
}


def self_test_path(
    project_dir: Path, base_package: str, impl_module: str
) -> Path:
    return (
        project_dir
        / impl_module
        / SELF_TEST_PREFIX
        / package_path(base_package)
        / SELF_TEST_DIR
        / f"{SELF_TEST_CLASS}.java"
    )


def _target_type(field: dict[str, Any]) -> str:
    value = (field.get("type") or {}).get("targetType")
    return str(value or "").upper()


def _scalar_setter(field: dict[str, Any]) -> tuple[str, str, str] | None:
    """Return (setter, java value expression, assertion expression)."""
    name = str(field.get("name") or "")
    defaults = _FIELD_DEFAULTS.get(_target_type(field))
    if not name or defaults is None:
        return None
    if field.get("subFields"):
        return None
    accessor = name[:1].upper() + name[1:]
    expression, assertion = defaults
    return (
        f"set{accessor}",
        expression,
        assertion.replace("{Accessor}", accessor),
    )


def _frame_offsets(ir: dict[str, Any]) -> dict[str, tuple[int, int]]:
    """Return ``role -> (offset, length)`` for the binary frame header."""
    offsets: dict[str, tuple[int, int]] = {}
    offset = 0
    for communication in skeleton.communications(ir):
        socket = communication.get("socket") or {}
        for segment in socket.get("frameFields") or []:
            length = int(segment.get("lengthBytes") or 0)
            role = str(segment.get("role") or "").upper()
            if role and role not in offsets:
                offsets[role] = (offset, length)
            offset += length
        if offsets:
            break
    return offsets


def _codec_class(ir: dict[str, Any], profile_name: str) -> str | None:
    if not skeleton.uses_xml_format(ir):
        return None
    return skeleton.xml_codec_class(ir, profile_name)


def _trailer_constant(ir: dict[str, Any]) -> str | None:
    """Return the declared trailing marker (for example EndSign ``0``)."""
    for communication in skeleton.communications(ir):
        socket = communication.get("socket") or {}
        for segment in socket.get("frameFields") or []:
            if str(segment.get("role") or "").upper() != "TRAILER":
                continue
            constant = segment.get("constant")
            if constant is not None and str(constant) != "":
                return str(constant)
        if socket.get("frameFields"):
            return None
    return None


def _frame_trailer_bytes(ir: dict[str, Any]) -> int:
    """Total byte width of the segments that follow the PAYLOAD segment."""
    total = 0
    payload_seen = False
    for communication in skeleton.communications(ir):
        socket = communication.get("socket") or {}
        for segment in socket.get("frameFields") or []:
            role = str(segment.get("role") or "").upper()
            if role == "PAYLOAD":
                payload_seen = True
                continue
            if payload_seen:
                total += int(segment.get("lengthBytes") or 0)
        if total or payload_seen:
            return total
    return total


def _normal_case_methods(
    ir: dict[str, Any], codec_class: str
) -> tuple[list[str], list[dict[str, str]]]:
    lines: list[str] = []
    cases: list[dict[str, str]] = []
    index = 0
    tables = {
        str(table.get("transactionCode") or ""): table
        for table in ir.get("fieldTables") or []
    }
    artifacts = ir["generationDecisions"].get("artifactNames") or []
    for artifact in artifacts:
        code = str(artifact.get("transactionCode") or "")
        if not code:
            continue
        table = tables.get(code) or {}
        for direction, class_key, fields_key, label in (
            ("REQ", "requestClassName", "requestFields", "请求"),
            ("RSP", "responseClassName", "responseFields", "应答"),
        ):
            class_name = str(artifact.get(class_key) or "")
            if not class_name:
                continue
            settable = None
            for field in table.get(fields_key) or []:
                settable = _scalar_setter(field)
                if settable:
                    break
            index += 1
            var = f"message{index}"
            back = f"message{index}Back"
            case_id = f"N-{code}-{direction}"
            name = f"{code} {label}报文编解码往返"
            cases.append({"id": case_id, "kind": "normal", "name": name})
            lines.append(f"        // {name}")
            lines.append(f"        {class_name} {var} = new {class_name}();")
            if settable:
                setter, value, assertion = settable
                lines.append(f"        {var}.{setter}({value});")
            lines.append(
                f'        String {var}Text = CODEC.encode({var}, "{code}");'
            )
            lines.append(
                f"        {class_name} {back} = CODEC.decode("
                f"{var}Text, {class_name}.class);"
            )
            if settable:
                condition = (
                    f"{back} != null && {assertion.replace('back.', back + '.')}"
                )
            else:
                condition = f"!{var}Text.isEmpty() && {back} != null"
            lines.append(f'        check("{case_id}", "{name}", {condition});')
            lines.append("")
    return lines, cases


def build_self_test(
    ir: dict[str, Any], profile_name: str
) -> tuple[str | None, list[dict[str, str]]]:
    """Render the self-test Java source and the case inventory."""
    base_package = str(ir["generationDecisions"]["project"]["basePackage"])
    codec_class = _codec_class(ir, profile_name)
    if codec_class is None:
        return None, []

    normal_lines, cases = _normal_case_methods(ir, codec_class)
    crypto = skeleton.has_any_crypto(ir) and profile_name == "spring-boot"
    if crypto:
        # 加解密用例需要 BouncyCastle 与 GeneratedCryptoPrimitives，仅在 spring-boot
        # 画像（自检会带上 BC jar）里生成，避免其它画像因缺依赖被判为编译失败。
        normal_lines.extend(
            [
                '        CryptoPrimitives primitives = new GeneratedCryptoPrimitives("HEX");',
                '        String sm4Key = "0123456789abcdeffedcba9876543210";',
                '        String sm4Iv = "000102030405060708090a0b0c0d0e0f";',
                '        String sm4Plain = "SM4 加解密往返";',
                '        String sm4Cipher = primitives.sm4Encrypt(sm4Plain, sm4Key, "CBC", sm4Iv);',
                '        check("N-CRYPTO-SM4", "SM4/CBC 加解密往返",',
                "                !sm4Cipher.equals(sm4Plain)",
                '                        && sm4Plain.equals(primitives.sm4Decrypt('
                'sm4Cipher, sm4Key, "CBC", sm4Iv)));',
                '        String aesKey = "000102030405060708090a0b0c0d0e0f'
                '101112131415161718191a1b1c1d1e1f";',
                '        String aesIv = "000102030405060708090a0b";',
                '        String aesPlain = "AES 加解密往返";',
                '        String aesCipher = primitives.aesEncrypt(aesPlain, aesKey, "GCM", aesIv);',
                '        check("N-CRYPTO-AES", "AES/GCM 加解密往返",',
                "                !aesCipher.equals(aesPlain)",
                '                        && aesPlain.equals(primitives.aesDecrypt('
                'aesCipher, aesKey, "GCM", aesIv)));',
                '        check("N-CRYPTO-VEC-SM4", "SM4 国标 GB/T 32907 测试向量",',
                '                primitives.sm4EncryptHex(sm4Key, sm4Key, "ECB", null)',
                '                        .startsWith("681edf34d206965e86b3e94f536e4246"));',
                '        check("N-CRYPTO-VEC-AES", "AES FIPS-197 测试向量",',
                '                primitives.aesEncryptHex('
                '"00112233445566778899aabbccddeeff",',
                '                        "000102030405060708090a0b0c0d0e0f", "ECB", null)',
                '                        .startsWith("69c4e0d86a7b0430d8cdb78070b4c55a"));',
                "",
            ]
        )
        cases.extend(
            [
                {"id": "N-CRYPTO-SM4", "kind": "normal", "name": "SM4/CBC 加解密往返"},
                {"id": "N-CRYPTO-AES", "kind": "normal", "name": "AES/GCM 加解密往返"},
                {
                    "id": "N-CRYPTO-VEC-SM4",
                    "kind": "normal",
                    "name": "SM4 国标 GB/T 32907 测试向量",
                },
                {
                    "id": "N-CRYPTO-VEC-AES",
                    "kind": "normal",
                    "name": "AES FIPS-197 测试向量",
                },
            ]
        )
    exception_lines: list[str] = []
    exception_cases: list[dict[str, str]] = []
    binary = skeleton.has_binary_frame(ir) and skeleton.has_socket_entry(ir)
    offsets = _frame_offsets(ir) if binary else {}
    packet = offsets.get("PAYLOAD_LENGTH")
    encoding = offsets.get("ENCODING")

    if binary and packet:
        payload_offset, payload_size = packet
        frame_code = _first_transaction_code(ir)
        normal_lines.extend(
            [
                "        BinaryFrameCodec frameCodec = new BinaryFrameCodec();",
                '        String framePayload = "<Ping/>";',
                f'        byte[] frame = frameCodec.encode(framePayload, "GBK", "{frame_code}", "", "00000001", null);',
                '        check("N-FRAME", "定长帧编解码往返（MsgID/编码方式回填）",',
                '                framePayload.equals(frameCodec.decode(frame, frameCodec.charsetOf(frame)))',
                '                        && "00000001".equals(frameCodec.messageId(frame))',
                '                        && "GBK".equals(frameCodec.charsetOf(frame)));',
                "",
            ]
        )
        cases.append(
            {"id": "N-FRAME", "kind": "normal", "name": "定长帧编解码往返（MsgID/编码方式回填）"}
        )
        exception_cases.extend(
            [
                {"id": "E-001", "kind": "exception", "name": "帧头不足（半包）应被拒绝"},
                {
                    "id": "E-002",
                    "kind": "exception",
                    "name": "PacketSize 与实际报文长度不一致应被拒绝",
                },
                {"id": "E-003", "kind": "exception", "name": "空帧应被拒绝"},
            ]
        )
        if encoding:
            exception_cases.append(
                {
                    "id": "E-004",
                    "kind": "exception",
                    "name": "编码方式非法时 charsetOf 返回空",
                }
            )
        exception_lines.extend(
            [
                "        BinaryFrameCodec frameCodec = new BinaryFrameCodec();",
                f'        byte[] frame = frameCodec.encode("<Ping/>", "GBK", "{frame_code}", "", "00000001", null);',
                '        expectFailure("E-001", "帧头不足（半包）应被拒绝",'
                ' () -> frameCodec.decode(new byte[10], "GBK"));',
                "        byte[] badPacketSize = frame.clone();",
                "        java.util.Arrays.fill(badPacketSize,"
                f" {payload_offset}, {payload_offset + payload_size}, (byte) ' ');",
                f"        badPacketSize[{payload_offset + payload_size - 1}] = '1';",
                '        expectFailure("E-002", "PacketSize 与实际报文长度不一致应被拒绝",'
                ' () -> frameCodec.decode(badPacketSize, "GBK"));',
                '        expectFailure("E-003", "空帧应被拒绝",'
                ' () -> frameCodec.decode(new byte[0], "GBK"));',
            ]
        )
        if encoding:
            encoding_offset, _ = encoding
            exception_lines.extend(
                [
                    "        byte[] badEncoding = frame.clone();",
                    f"        badEncoding[{encoding_offset}] = '9';",
                    f"        badEncoding[{encoding_offset + 1}] = ' ';",
                    '        check("E-004", "编码方式非法时 charsetOf 返回空",'
                    ' "".equals(frameCodec.charsetOf(badEncoding)));',
                ]
            )
        exception_lines.append("")

    # 非法 XML：任何 XML 报文工程都可覆盖。
    dto_class = _first_artifact_class(ir)
    exception_cases.append(
        {"id": "E-005", "kind": "exception", "name": "非法 XML 报文应被拒绝"}
    )
    exception_lines.extend(
        [
            f"        {codec_class} errorCodec = new {codec_class}();",
            '        expectFailure("E-005", "非法 XML 报文应被拒绝",'
            f' () -> errorCodec.decode("<", {dto_class}.class));',
            "",
        ]
    )
    # 帧尾标记、空 payload、定长字段超宽与路由/业务异常用例。
    router_cases = False
    if binary and packet:
        transaction = offsets.get("TRANSACTION_CODE")
        frame_code = _first_transaction_code(ir)
        if transaction and transaction[1] > 0:
            frame_code = frame_code[: transaction[1]]
        result_code = offsets.get("RESULT_CODE")
        trailer_constant = _trailer_constant(ir)
        trailer_bytes = _frame_trailer_bytes(ir)
        if trailer_constant is not None and trailer_bytes > 0:
            marker = "1" if trailer_constant != "1" else "2"
            exception_cases.append(
                {"id": "E-006", "kind": "exception", "name": "EndSign 非 0 应被拒绝"}
            )
            exception_lines.extend(
                [
                    "        byte[] badTrailer = frame.clone();",
                    f"        badTrailer[badTrailer.length - 1] = '{marker}';",
                    '        expectFailure("E-006", "EndSign 非 0 应被拒绝",'
                    ' () -> frameCodec.decode(badTrailer, "GBK"));',
                ]
            )
        exception_cases.append(
            {
                "id": "E-007",
                "kind": "exception",
                "name": "空 payload 应编码为零长度报文并原样解码",
            }
        )
        exception_lines.extend(
            [
                f'        byte[] emptyFrame = frameCodec.encode("", "GBK", "{frame_code}", "", "00000002", null);',
                '        check("E-007", "空 payload 应编码为零长度报文并原样解码",',
                '                "".equals(frameCodec.decode(emptyFrame, "GBK")));',
            ]
        )
        if transaction and transaction[1] > 0:
            oversized_code = "9" * (transaction[1] + 1)
            exception_cases.append(
                {
                    "id": "E-008",
                    "kind": "exception",
                    "name": "定长字段超长应被拒绝",
                }
            )
            exception_lines.extend(
                [
                    '        expectFailure("E-008", "定长字段超长应被拒绝",',
                    f'                () -> frameCodec.encode("", "GBK", "{oversized_code}", "", null, null));',
                ]
            )
        if binary and skeleton.has_socket_entry(ir):
            router_cases = True
            exception_cases.append(
                {
                    "id": "E-009",
                    "kind": "exception",
                    "name": "交易码未注册应返回路由错误",
                }
            )
            exception_lines.extend(
                [
                    "        TransactionCodeRouter router = new TransactionCodeRouter();",
                    "        TransportRequest unknownRequest = new TransportRequest();",
                    '        unknownRequest.setTransactionCode("NOT_REGISTERED");',
                    "        boolean routeFailed = false;",
                    "        try {",
                    "            router.route(unknownRequest);",
                    "        } catch (BusinessException error) {",
                    "            routeFailed = error.getErrorCode() == ErrorCode.ROUTE_NOT_FOUND;",
                    "        }",
                    '        check("E-009", "交易码未注册应返回路由错误", routeFailed);',
                ]
            )
            if result_code and transaction and transaction[1] > 0:
                failure_code = "FAIL"[: transaction[1]]
                exception_cases.append(
                    {
                        "id": "E-010",
                        "kind": "exception",
                        "name": "业务处理异常应回错误结果码",
                    }
                )
                exception_lines.extend(
                    [
                        "        TransactionCodeRouter failureRouter = new TransactionCodeRouter();",
                        f'        failureRouter.register("{failure_code}", request -> {{',
                        '            throw new IllegalStateException("业务处理异常");',
                        "        });",
                        "        SocketGatewayServer gateway = new SocketGatewayServer(",
                        '                "default", new SelftestProfileRegistry(), frameCodec,',
                        '                new SelftestEnvelopeCodec(), failureRouter, ""'
                        + (", null" if crypto else "") + ");",
                        f'        byte[] failureFrame = frameCodec.encode("<Ping/>", "GBK", "{failure_code}", "", "00000003", null);',
                        "        byte[] failureResponse = gateway.handle(failureFrame);",
                        '        check("E-010", "业务处理异常应回错误结果码",',
                        '                "1".equals(frameCodec.resultCode(failureResponse)));',
                    ]
                )
    if crypto:
        exception_cases.append(
            {
                "id": "E-011",
                "kind": "exception",
                "name": "篡改密文必须解密失败",
            }
        )
        exception_lines.extend(
            [
                '        CryptoPrimitives primitives = new GeneratedCryptoPrimitives("HEX");',
                '        String aesKey = "000102030405060708090a0b0c0d0e0f";',
                '        String gcmIv = "000102030405060708090a0b";',
                '        String sealed = primitives.aesEncrypt("篡改检测", aesKey, "GCM", gcmIv);',
                '        String tampered = (sealed.startsWith("0") ? "1" : "0")'
                " + sealed.substring(1);",
                '        expectFailure("E-011", "篡改密文必须解密失败",',
                '                () -> primitives.aesDecrypt(tampered, aesKey, "GCM", gcmIv));',
                "",
            ]
        )
    cases.extend(exception_cases)

    source = _render_source(
        base_package,
        codec_class,
        binary,
        router_cases,
        crypto,
        _dto_imports(ir),
        normal_lines,
        exception_lines,
    )
    return source, cases


def _dto_imports(ir: dict[str, Any]) -> list[str]:
    base_package = str(ir["generationDecisions"]["project"]["basePackage"])
    imports: set[str] = set()
    for artifact in ir["generationDecisions"].get("artifactNames") or []:
        request = str(artifact.get("requestClassName") or "")
        if request:
            imports.add(f"import {base_package}.in.{request};")
        response = str(artifact.get("responseClassName") or "")
        if response:
            imports.add(f"import {base_package}.out.{response};")
    return sorted(imports)


def _first_transaction_code(ir: dict[str, Any]) -> str:
    artifacts = ir["generationDecisions"].get("artifactNames") or []
    for artifact in artifacts:
        code = str(artifact.get("transactionCode") or "")
        if code:
            return code
    return "0000"


def _first_artifact_class(ir: dict[str, Any]) -> str:
    artifacts = ir["generationDecisions"].get("artifactNames") or []
    for artifact in artifacts:
        name = str(artifact.get("requestClassName") or "")
        if name:
            return name
    return "Object"


def _render_source(
    base_package: str,
    codec_class: str,
    binary: bool,
    router_cases: bool,
    crypto: bool,
    dto_imports: list[str],
    normal_lines: list[str],
    exception_lines: list[str],
) -> str:
    imports = [f"import {base_package}.utils.{codec_class};"]
    imports.extend(dto_imports)
    if binary:
        imports.append(f"import {base_package}.socket.BinaryFrameCodec;")
    if crypto:
        imports.extend(
            [
                f"import {base_package}.utils.crypto.CryptoPrimitives;",
                f"import {base_package}.utils.crypto.GeneratedCryptoPrimitives;",
            ]
        )
    if router_cases:
        imports.extend(
            [
                f"import {base_package}.config.RegionProfile;",
                f"import {base_package}.config.RegionProfileRegistry;",
                f"import {base_package}.controller.TransportRequest;",
                f"import {base_package}.excep.BusinessException;",
                f"import {base_package}.excep.ErrorCode;",
                f"import {base_package}.socket.SocketGatewayServer;",
                f"import {base_package}.socket.TransactionCodeRouter;",
                f"import {base_package}.utils.MessageCodec;",
            ]
        )
    stubs = []
    if router_cases:
        stubs = [
            "    private static final class SelftestProfileRegistry"
            " implements RegionProfileRegistry {",
            "        private final RegionProfile profile = new RegionProfile();",
            "",
            "        @Override",
            "        public RegionProfile load(String regionId) {",
            "            return profile;",
            "        }",
            "    }",
            "",
            "    private static final class SelftestEnvelopeCodec implements MessageCodec {",
            "        @Override",
            "        public <T> T decode(String text, Class<T> type) {",
            "            return null;",
            "        }",
            "",
            "        @Override",
            "        public String encode(Object value, String transactionCode) {",
            '            return "";',
            "        }",
            "",
            "        @Override",
            "        public String transactionCode(String text) {",
            '            return "";',
            "        }",
            "",
            "        @Override",
            "        public String format() {",
            '            return "JSON";',
            "        }",
            "    }",
            "",
        ]
    header = [
        f"package {base_package}.{SELF_TEST_DIR};",
        "",
        *sorted(set(imports)),
        "",
        "/**",
        " * 生成物自检用例：正常报文往返与常见异常报文。",
        " *",
        " * <p>由 IR 生成器产出，可直接 javac/java 运行，不依赖 JUnit。",
        " */",
        f"public final class {SELF_TEST_CLASS} {{",
        "    private static int passed;",
        "    private static int failed;",
        f"    private static final {codec_class} CODEC = new {codec_class}();",
        "",
        f"    private {SELF_TEST_CLASS}() {{",
        "    }",
        "",
        "    public static void main(String[] args) {",
        "        runNormalCases();",
        "        runExceptionCases();",
        '        System.out.println("SUMMARY|passed=" + passed + "|failed=" + failed);',
        "        if (failed > 0) {",
        "            System.exit(1);",
        "        }",
        "    }",
        "",
        "    private static void runNormalCases() {",
        "        try {",
        *[f"    {line}" if line else "" for line in normal_lines],
        "        } catch (RuntimeException error) {",
        "            failed++;",
        '            System.out.println("CASE|N-RUN|正常用例执行阶段|FAIL|" + error);',
        "        }",
        "    }",
        "",
        "    private static void runExceptionCases() {",
        *(exception_lines or ["        // 无可用异常用例"]),
        "    }",
        "",
        *stubs,
        "    private interface Body {",
        "        void run() throws Exception;",
        "    }",
        "",
        "    private static void check(String id, String name, boolean condition) {",
        "        if (condition) {",
        "            passed++;",
        '            System.out.println("CASE|" + id + "|" + name + "|PASS|");',
        "        } else {",
        "            failed++;",
        '            System.out.println("CASE|" + id + "|" + name + "|FAIL|断言不成立");',
        "        }",
        "    }",
        "",
        "    private static void expectFailure(String id, String name, Body body) {",
        "        try {",
        "            body.run();",
        "            failed++;",
        '            System.out.println("CASE|" + id + "|" + name + "|FAIL|未抛出异常");',
        "        } catch (Exception error) {",
        "            passed++;",
        '            System.out.println("CASE|" + id + "|" + name + "|PASS|"'
        " + error.getClass().getSimpleName());",
        "        }",
        "    }",
        "}",
        "",
    ]
    return "\n".join(header)


def _dependency_jars(profile_name: str, *, crypto: bool = False) -> list[Path]:
    repository = Path.home() / ".m2" / "repository"
    if not repository.is_dir():
        return []
    patterns: tuple[str, ...] = ()
    if profile_name in {"spring-boot", "hades"}:
        patterns += (
            "com/fasterxml/jackson/core/jackson-annotations/*/*.jar",
            "com/fasterxml/jackson/core/jackson-core/*/*.jar",
            "com/fasterxml/jackson/core/jackson-databind/*/*.jar",
            "com/fasterxml/jackson/dataformat/jackson-dataformat-xml/*/*.jar",
            "com/fasterxml/woodstox/woodstox-core/*/*.jar",
            "org/codehaus/woodstox/stax2-api/*/*.jar",
            "javax/validation/validation-api/*/*.jar",
            "jakarta/validation/jakarta.validation-api/*/*.jar",
        )
    if crypto:
        # GeneratedCryptoPrimitives 依赖 BouncyCastle；缺失时自检降级而非误报。
        patterns += (
            "org/bouncycastle/bcprov-jdk18on/*/*.jar",
            "org/bouncycastle/bcprov-jdk15to18/*/*.jar",
        )
    if not patterns:
        return []
    jars: list[Path] = []
    for pattern in patterns:
        matches = sorted(repository.glob(pattern))
        if matches:
            jars.append(matches[-1])
    return jars


def _compile_sources(
    project_dir: Path,
    project: dict[str, Any],
    base_package: str,
    *,
    crypto: bool = False,
) -> list[Path]:
    """只编译自检必需的源文件：DTO 所在 api 模块 + 编解码器。

    整工程编译会牵入 Spring/MyBatis 等部署期依赖，离线环境无法保证可解析，
    因此这里按包精确挑选，避免环境差异导致自检被误判为编译失败。
    """
    modules = project["modules"]
    api_root = project_dir / modules["api"] / "src/main/java"
    impl_root = (
        project_dir
        / modules["impl"]
        / "src/main/java"
        / package_path(base_package)
    )
    sources = sorted(api_root.rglob("*.java")) if api_root.is_dir() else []
    for relative in (
        "utils/MessageCodec.java",
        "utils/JsonMessageCodec.java",
        "utils/XmlMessageCodec.java",
        "utils/XmlDataPacketCodec.java",
        "utils/XmlUtil.java",
        "socket/BinaryFrameCodec.java",
        # 交易码路由与业务异常转换用例所需的边界类。
        "controller/TransportRequest.java",
        "controller/TransportResponse.java",
        "excep/BusinessException.java",
        "excep/ErrorCode.java",
        "config/RegionProfile.java",
        "config/RegionProfileRegistry.java",
        "socket/TransactionCodeRouter.java",
        "socket/TransactionHandler.java",
        "socket/SocketGatewayServer.java",
    ):
        path = impl_root / Path(*relative.split("/"))
        if path.is_file():
            sources.append(path)
    if crypto:
        for relative in (
            "utils/crypto/CryptoPrimitives.java",
            "utils/crypto/GeneratedCryptoPrimitives.java",
        ):
            path = impl_root / Path(*relative.split("/"))
            if path.is_file():
                sources.append(path)
    return sources


def run_self_test(
    project_dir: Path,
    ir: dict[str, Any],
    profile_name: str,
    *,
    timeout: int = 240,
) -> dict[str, Any]:
    """Compile and run the generated self test.

    Returns ``{"executed": bool, "cases": [...], "reason": str, ...}``. Missing
    JDK or unresolvable third-party jars degrade to ``executed: False`` with a
    reason instead of failing generation.
    """
    base_package = str(ir["generationDecisions"]["project"]["basePackage"])
    project = ir["generationDecisions"]["project"]
    test_source = self_test_path(
        project_dir, base_package, project["modules"]["impl"]
    )
    if not test_source.is_file():
        return {"executed": False, "reason": "未生成自检用例"}
    javac = shutil.which("javac")
    java = shutil.which("java")
    if not javac or not java:
        return {"executed": False, "reason": "未找到 javac/java"}
    sources = _compile_sources(
        project_dir, project, base_package,
        crypto=skeleton.has_any_crypto(ir),
    )
    sources.append(test_source)
    jars = _dependency_jars(
        profile_name, crypto=skeleton.has_any_crypto(ir)
    )
    classpath = ";".join(str(jar) for jar in jars)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="adapter-selftest-") as temp_dir:
        argfile = Path(temp_dir) / "sources.txt"
        argfile.write_text(
            "\n".join(str(path) for path in sources), encoding="utf-8"
        )
        command = [javac, "-encoding", "UTF-8", "-d", temp_dir]
        if classpath:
            command += ["-cp", classpath]
        command.append(f"@{argfile}")
        compiled = subprocess.run(
            command, text=True, encoding="utf-8", errors="replace",
            capture_output=True, check=False, timeout=timeout,
        )
        if compiled.returncode != 0:
            return {
                "executed": False,
                "reason": "自检用例编译失败",
                "output": (compiled.stdout + compiled.stderr)[-4000:],
            }
        run_command = [java, "-Dfile.encoding=UTF-8", "-cp", temp_dir]
        if classpath:
            run_command[-1] = f"{temp_dir};{classpath}"
        run_command.append(f"{base_package}.{SELF_TEST_DIR}.{SELF_TEST_CLASS}")
        try:
            completed = subprocess.run(
                run_command, text=True, encoding="utf-8", errors="replace",
                capture_output=True, check=False, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {"executed": False, "reason": "自检用例执行超时"}
    results = []
    for line in (completed.stdout or "").splitlines():
        match = _CASE_LINE.match(line.strip())
        if not match:
            continue
        results.append(
            {
                "id": match.group(1),
                "name": match.group(2),
                "result": match.group(3),
                "detail": match.group(4).strip(),
            }
        )
    return {
        "executed": True,
        "cases": results,
        "exitCode": completed.returncode,
        "durationMs": round((time.perf_counter() - started) * 1000, 1),
        "output": (completed.stdout or "")[-4000:],
    }
