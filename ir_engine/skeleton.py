"""Skeleton file inventory and IR-driven trimming rules.

This module is the single source of truth shared by the generator and the
validator: the generator writes exactly the files selected here, and the
validator expects exactly the same set. Keeping both sides on one selector
prevents the "generated but unexpected" and "expected but missing" drift.
"""

from __future__ import annotations

import re
from typing import Any

#: 模板占位符形如 ``${interact_class}``，只由小写字母/数字/下划线组成。
TEMPLATE_PLACEHOLDER_RE = re.compile(r"\$\{[a-z][a-z0-9_]*\}")
#: Java 字符串字面量（含转义），用于排除 ``@Value("${...}")`` 这类 Spring 属性占位符。
JAVA_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')

#: (template_name, relative_posix_path_within_java_root, package_suffix)
IMPL_JAVA_FILES: tuple[tuple[str, str, str], ...] = (
    ("skeleton/boot_Application.java.tpl", "boot/Application.java", "boot"),
    ("skeleton/config_ApplicationConstruct.java.tpl", "config/ApplicationConstruct.java", "config"),
    ("skeleton/config_ApolloConfig.java.tpl", "config/ApolloConfig.java", "config"),
    ("skeleton/config_BusinessConstruct.java.tpl", "config/BusinessConstruct.java", "config"),
    ("skeleton/config_DownstreamConstruct.java.tpl", "config/DownstreamConstruct.java", "config"),
    ("skeleton/config_FilterConfig.java.tpl", "config/FilterConfig.java", "config"),
    ("skeleton/config_InMemoryRegionProfileRegistry.java.tpl", "config/InMemoryRegionProfileRegistry.java", "config"),
    ("skeleton/config_RegionProfile.java.tpl", "config/RegionProfile.java", "config"),
    ("skeleton/config_RegionProfileRegistry.java.tpl", "config/RegionProfileRegistry.java", "config"),
    ("skeleton/config_SocketConstruct.java.tpl", "config/SocketConstruct.java", "config"),
    ("skeleton/constant_Const.java.tpl", "constant/Const.java", "constant"),
    ("skeleton/controller_MethodLevelRouter.java.tpl", "controller/MethodLevelRouter.java", "controller"),
    ("skeleton/controller_TransportRequest.java.tpl", "controller/TransportRequest.java", "controller"),
    ("skeleton/controller_TransportResponse.java.tpl", "controller/TransportResponse.java", "controller"),
    ("skeleton/esb_EsbClient.java.tpl", "esb/EsbClient.java", "esb"),
    ("skeleton/esb_MockBackend.java.tpl", "esb/MockBackend.java", "esb"),
    ("skeleton/excep_BusinessException.java.tpl", "excep/BusinessException.java", "excep"),
    ("skeleton/excep_ErrorCode.java.tpl", "excep/ErrorCode.java", "excep"),
    ("skeleton/filter_RequestFilter.java.tpl", "filter/RequestFilter.java", "filter"),
    ("skeleton/filter_TraceRequestFilter.java.tpl", "filter/TraceRequestFilter.java", "filter"),
    ("skeleton/impl_AbstractInteractTemplate.java.tpl", "impl/AbstractInteractTemplate.java", "impl"),
    ("skeleton/job_ExampleJob.java.tpl", "job/ExampleJob.java", "job"),
    ("skeleton/manager_AbstractBizManager.java.tpl", "manager/AbstractBizManager.java", "manager"),
    ("skeleton/manager_BizProcessor.java.tpl", "manager/BizProcessor.java", "manager"),
    ("skeleton/manager_DownstreamClient.java.tpl", "manager/DownstreamClient.java", "manager"),
    ("skeleton/manager_LocalSerialNoGenerator.java.tpl", "manager/LocalSerialNoGenerator.java", "manager"),
    ("skeleton/manager_RedisSerialNoGenerator.java.tpl", "manager/RedisSerialNoGenerator.java", "manager"),
    ("skeleton/manager_SerialNoGenerator.java.tpl", "manager/SerialNoGenerator.java", "manager"),
    ("skeleton/socket_SocketClient.java.tpl", "socket/SocketClient.java", "socket"),
    ("skeleton/socket_SocketFrameCodec.java.tpl", "socket/SocketFrameCodec.java", "socket"),
    ("skeleton/socket_BinaryFrameCodec.java.tpl", "socket/BinaryFrameCodec.java", "socket"),
    ("skeleton/socket_SocketGatewayServer.java.tpl", "socket/SocketGatewayServer.java", "socket"),
    ("skeleton/socket_SocketServer.java.tpl", "socket/SocketServer.java", "socket"),
    ("skeleton/socket_TransactionCodeRouter.java.tpl", "socket/TransactionCodeRouter.java", "socket"),
    ("skeleton/socket_TransactionHandler.java.tpl", "socket/TransactionHandler.java", "socket"),
    ("skeleton/utils_CodeMappingAdapter.java.tpl", "utils/CodeMappingAdapter.java", "utils"),
    ("skeleton/utils_CommonUtil.java.tpl", "utils/CommonUtil.java", "utils"),
    ("skeleton/utils_ConfiguredCodeMappingAdapter.java.tpl", "utils/ConfiguredCodeMappingAdapter.java", "utils"),
    ("skeleton/utils_ConfiguredFieldMappingAdapter.java.tpl", "utils/ConfiguredFieldMappingAdapter.java", "utils"),
    ("skeleton/utils_DefaultFormatAdapter.java.tpl", "utils/DefaultFormatAdapter.java", "utils"),
    ("skeleton/utils_FieldMappingAdapter.java.tpl", "utils/FieldMappingAdapter.java", "utils"),
    ("skeleton/utils_FormatAdapter.java.tpl", "utils/FormatAdapter.java", "utils"),
    ("skeleton/utils_JsonMessageCodec.java.tpl", "utils/JsonMessageCodec.java", "utils"),
    ("skeleton/utils_MessageCodec.java.tpl", "utils/MessageCodec.java", "utils"),
    ("skeleton/utils_MessageCodecRegistry.java.tpl", "utils/MessageCodecRegistry.java", "utils"),
    ("skeleton/utils_XmlDataPacketCodec.java.tpl", "utils/XmlDataPacketCodec.java", "utils"),
    ("skeleton/utils_XmlMessageCodec.java.tpl", "utils/XmlMessageCodec.java", "utils"),
    ("skeleton/utils_XmlUtil.java.tpl", "utils/XmlUtil.java", "utils"),
    ("skeleton/utils_crypto_CipherResult.java.tpl", "utils/crypto/CipherResult.java", "utils.crypto"),
    ("skeleton/utils_crypto_CipherSuite.java.tpl", "utils/crypto/CipherSuite.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoConfig.java.tpl", "utils/crypto/CryptoConfig.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoPrimitives.java.tpl", "utils/crypto/CryptoPrimitives.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoProvider.java.tpl", "utils/crypto/CryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoTransport.java.tpl", "utils/crypto/CryptoTransport.java", "utils.crypto"),
    ("skeleton/utils_crypto_EnvelopeCryptoProvider.java.tpl", "utils/crypto/EnvelopeCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_GeneratedCryptoPrimitives.java.tpl", "utils/crypto/GeneratedCryptoPrimitives.java", "utils.crypto"),
    ("skeleton/utils_crypto_NoopCryptoProvider.java.tpl", "utils/crypto/NoopCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_StaticSm4EcbCryptoProvider.java.tpl", "utils/crypto/StaticSm4EcbCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_SymmetricCryptoProvider.java.tpl", "utils/crypto/SymmetricCryptoProvider.java", "utils.crypto"),
    ("skeleton/ws_cxf_interceptor_SoapClientInterceptor.java.tpl", "ws/cxf/interceptor/SoapClientInterceptor.java", "ws.cxf.interceptor"),
    ("skeleton/ws_cxf_interceptor_SoapServerInterceptor.java.tpl", "ws/cxf/interceptor/SoapServerInterceptor.java", "ws.cxf.interceptor"),
)

#: (template_name, relative_posix_path_within_db_java_root, package_suffix)
DB_JAVA_FILES: tuple[tuple[str, str, str], ...] = (
    ("skeleton/db_AdapterRecordMapper.java.tpl", "db2/mapper/AdapterRecordMapper.java", "db2.mapper"),
    ("skeleton/db_AdapterRecord.java.tpl", "db2/model/AdapterRecord.java", "db2.model"),
)

#: Skeleton files that only make sense when the IR declares a SOCKET entry.
#: ``RequestFilter``/``FilterConfig`` sit on ``TransportRequest`` and
#: ``EsbClient``/``DownstreamConstruct`` sit on the CXF interceptor, so they
#: are trimmed together with the transport layer instead of leaving dangling
#: imports in an HTTP-only project.
TRANSPORT_IMPL_PATHS: frozenset[str] = frozenset(
    {
        "config/SocketConstruct.java",
        "config/DownstreamConstruct.java",
        "config/FilterConfig.java",
        "controller/TransportRequest.java",
        "controller/TransportResponse.java",
        "esb/EsbClient.java",
        "filter/RequestFilter.java",
        "filter/TraceRequestFilter.java",
        "socket/SocketClient.java",
        "socket/SocketFrameCodec.java",
        "socket/BinaryFrameCodec.java",
        "socket/SocketGatewayServer.java",
        "socket/SocketServer.java",
        "socket/TransactionCodeRouter.java",
        "socket/TransactionHandler.java",
        "ws/cxf/interceptor/SoapClientInterceptor.java",
        "ws/cxf/interceptor/SoapServerInterceptor.java",
    }
)

#: adapter.* 配置集中入口；只有 Spring 画像（spring-boot/hades）需要它。
APOLLO_CONFIG_PATH = "config/ApolloConfig.java"

#: XML 编解码文件：没有公共报文头时用数据包编解码器，有报文头时用报文封装编解码器。
XML_MESSAGE_CODEC_PATH = "utils/XmlMessageCodec.java"
XML_DATA_PACKET_CODEC_PATH = "utils/XmlDataPacketCodec.java"
XML_IMPL_PATHS: frozenset[str] = frozenset(
    {
        XML_MESSAGE_CODEC_PATH,
        XML_DATA_PACKET_CODEC_PATH,
        "utils/XmlUtil.java",
    }
)

#: DB files that infer tables/models; only emitted when the IR declares
#: persistence. The DB module itself stays so the empty extension point and
#: its pom remain available.
DB_INFERRED_PATHS: frozenset[str] = frozenset(
    {
        "db2/mapper/AdapterRecordMapper.java",
        "db2/model/AdapterRecord.java",
    }
)

DB_MAPPER_RESOURCE = "db2/mapper/AdapterRecordMapper.xml"

#: Provider abstractions are only emitted when the IR declares a scheme other
#: than NONE; a project without cryptography keeps no crypto package at all.
CRYPTO_PROVIDER_PATHS: frozenset[str] = frozenset(
    {
        "utils/crypto/CipherResult.java",
        "utils/crypto/CipherSuite.java",
        "utils/crypto/CryptoConfig.java",
        "utils/crypto/CryptoPrimitives.java",
        "utils/crypto/CryptoProvider.java",
        "utils/crypto/CryptoTransport.java",
        "utils/crypto/EnvelopeCryptoProvider.java",
        "utils/crypto/GeneratedCryptoPrimitives.java",
        "utils/crypto/NoopCryptoProvider.java",
        "utils/crypto/StaticSm4EcbCryptoProvider.java",
        "utils/crypto/SymmetricCryptoProvider.java",
    }
)

#: 生成期枚举校验：IR 出现枚举外的取值必须在此失败，不能悄悄回落到 SM4/ECB。
CRYPTO_SCHEMES: frozenset[str] = frozenset(
    {"NONE", "ENVELOPE_SM2_SM4", "STATIC_SM4_ECB", "SYMMETRIC", "ENVELOPE"}
)
CRYPTO_PAYLOAD_CIPHERS: frozenset[str] = frozenset({"NONE", "SM4", "AES", "TRIPLE_DES"})
CRYPTO_MODES: frozenset[str] = frozenset({"NONE", "ECB", "CBC", "GCM", "CFB"})
CRYPTO_IV_POLICIES: frozenset[str] = frozenset(
    {"NONE", "STATIC_REFERENCE", "RANDOM_PER_MESSAGE"}
)
CRYPTO_CIPHERTEXT_ENCODINGS: frozenset[str] = frozenset({"NONE", "BASE64", "HEX"})
#: 需要每报文 IV 的模式；ECB 不使用 IV。
CRYPTO_IV_MODES: frozenset[str] = frozenset({"CBC", "GCM", "CFB"})

#: Template noise that no longer matches a maintainable Spring project:
#: empty business/context scaffolding, the unused method-level router, the
#: example job, and client-side esb stubs. They stay in the inventory only so
#: the validator can subtract them through the same single source of truth.
LEGACY_SKELETON_PATHS: frozenset[str] = frozenset(
    {
        "config/BusinessConstruct.java",
        "config/DownstreamConstruct.java",
        "controller/MethodLevelRouter.java",
        "esb/EsbClient.java",
        "esb/MockBackend.java",
        "impl/AbstractInteractTemplate.java",
        "job/ExampleJob.java",
        "manager/AbstractBizManager.java",
        "manager/BizProcessor.java",
        "manager/DownstreamClient.java",
    }
)


def crypto_schemes(ir: dict[str, Any]) -> set[str]:
    return {
        str(policy.get("schemeId") or "").upper()
        for policy in (ir.get("cryptography") or {}).get("policies") or []
        if isinstance(policy, dict)
    }


def has_envelope_crypto(ir: dict[str, Any]) -> bool:
    return "ENVELOPE_SM2_SM4" in crypto_schemes(ir)


def has_any_crypto(ir: dict[str, Any]) -> bool:
    """True when any transaction declares a non-NONE cryptography scheme."""
    return bool(
        crypto_schemes(ir)
        & {"ENVELOPE_SM2_SM4", "STATIC_SM4_ECB", "SYMMETRIC", "ENVELOPE"}
    )


def validate_crypto_policies(ir: dict[str, Any]) -> None:
    """生成期校验加解密枚举，避免未知取值被静默降级成 SM4/ECB。

    JSON Schema 已约束枚举，但生成器也可能吃到旧版/手工拼装的 IR；这里再
    校验一次，错误信息直接指出交易码与字段，便于确认环节定位。
    """
    deviations: list[str] = []
    policies = (ir.get("cryptography") or {}).get("policies") or []
    for index, policy in enumerate(policies):
        if not isinstance(policy, dict):
            continue
        transaction_code = str(policy.get("transactionCode") or f"#{index}")
        scheme = str(policy.get("schemeId") or "").upper()
        if scheme not in CRYPTO_SCHEMES:
            deviations.append(
                f"{transaction_code}: schemeId={scheme!r} 不在 {sorted(CRYPTO_SCHEMES)} 内"
            )
        algorithms = policy.get("algorithms") or {}
        if not isinstance(algorithms, dict):
            algorithms = {}
        cipher = str(algorithms.get("payloadCipher") or "").upper()
        if cipher and cipher not in CRYPTO_PAYLOAD_CIPHERS:
            deviations.append(
                f"{transaction_code}: payloadCipher={cipher!r} 不在 {sorted(CRYPTO_PAYLOAD_CIPHERS)} 内"
            )
        mode = str(algorithms.get("mode") or "").upper()
        if isinstance(algorithms.get("mode"), str) and mode not in CRYPTO_MODES:
            deviations.append(
                f"{transaction_code}: mode={mode!r} 不在 {sorted(CRYPTO_MODES)} 内"
            )
        iv_policy = str(policy.get("ivPolicy") or "").upper()
        if iv_policy and iv_policy not in CRYPTO_IV_POLICIES:
            deviations.append(
                f"{transaction_code}: ivPolicy={iv_policy!r} 不在 {sorted(CRYPTO_IV_POLICIES)} 内"
            )
        encoding = policy.get("ciphertextEncoding")
        if isinstance(encoding, str):
            upper = encoding.upper()
            if upper not in CRYPTO_CIPHERTEXT_ENCODINGS:
                deviations.append(
                    f"{transaction_code}: ciphertextEncoding={encoding!r} 不在 "
                    f"{sorted(CRYPTO_CIPHERTEXT_ENCODINGS)} 内"
                )
    if deviations:
        from ir_engine.common import IRValidationError

        raise IRValidationError(deviations)


def communications(ir: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in (ir.get("communications") or [])
        if isinstance(item, dict)
    ]


def has_socket_entry(ir: dict[str, Any]) -> bool:
    return any(
        str(item.get("entryType") or "").upper() == "SOCKET"
        for item in communications(ir)
    )


def has_binary_frame(ir: dict[str, Any]) -> bool:
    """True when a socket binding declares an ordered fixed-frame layout."""
    for item in communications(ir):
        socket = item.get("socket")
        if not isinstance(socket, dict):
            continue
        if str(socket.get("framing") or "").upper() != "BINARY_FRAME":
            continue
        if socket.get("frameFields"):
            return True
    return False


def has_xml_entry(ir: dict[str, Any]) -> bool:
    if has_socket_entry(ir):
        return True
    return any(
        str(item.get("messageFormat") or "").upper() == "XML"
        for item in communications(ir)
    )


def uses_xml_format(ir: dict[str, Any]) -> bool:
    return any(
        str(item.get("messageFormat") or "").upper() == "XML"
        for item in communications(ir)
    )


def has_message_envelope(ir: dict[str, Any]) -> bool:
    """True when the document declares a common message head/body wrapper."""
    return bool(ir.get("messageEnvelopes"))


def xml_codec_class(ir: dict[str, Any], profile_name: str = "plain-java") -> str:
    """XML 报文按“是否有公共报文头”选择编解码器。

    数据包编解码器基于 Jackson 的 ``XmlMapper``，只有带 Jackson 依赖的
    ``spring-boot`` / ``hades`` profile 才能编译；``plain-java`` profile
    没有该依赖，继续使用纯 JDK 的报文封装编解码器。
    """
    if profile_name not in {"spring-boot", "hades"}:
        return "XmlMessageCodec"
    if uses_xml_format(ir) and not has_message_envelope(ir):
        return "XmlDataPacketCodec"
    return "XmlMessageCodec"


def requires_full_skeleton(ir: dict[str, Any]) -> bool:
    """SOCKET/XML 入口需要传输层、编解码器与运行时装配，不能裁剪骨架。"""
    return has_socket_entry(ir) or has_xml_entry(ir)


def has_persistence(ir: dict[str, Any]) -> bool:
    decisions = ir.get("generationDecisions") or {}
    plans = decisions.get("persistencePlans") or []
    return any(
        isinstance(plan, dict)
        and str(plan.get("mode") or "").upper() not in {"", "NONE"}
        for plan in plans
    )


def impl_java_file_enabled(
    relative_posix: str, ir: dict[str, Any], profile_name: str = "plain-java"
) -> bool:
    if relative_posix in LEGACY_SKELETON_PATHS:
        return False
    if relative_posix == APOLLO_CONFIG_PATH and profile_name not in {
        "spring-boot",
        "hades",
    }:
        # plain-java 没有 Spring，配置仍由 System.getProperty 直接读取。
        return False
    if relative_posix in TRANSPORT_IMPL_PATHS and not has_socket_entry(ir):
        return False
    if relative_posix == "socket/SocketFrameCodec.java" and has_binary_frame(ir):
        return False
    if relative_posix == "socket/BinaryFrameCodec.java" and not has_binary_frame(ir):
        return False
    if relative_posix in XML_IMPL_PATHS and not has_xml_entry(ir):
        return False
    if relative_posix in (XML_MESSAGE_CODEC_PATH, XML_DATA_PACKET_CODEC_PATH):
        selected = xml_codec_class(ir, profile_name)
        keep = (
            XML_DATA_PACKET_CODEC_PATH
            if selected == "XmlDataPacketCodec"
            else XML_MESSAGE_CODEC_PATH
        )
        return relative_posix == keep
    if relative_posix in CRYPTO_PROVIDER_PATHS and not has_any_crypto(ir):
        return False
    return True


def db_java_file_enabled(relative_posix: str, ir: dict[str, Any]) -> bool:
    if relative_posix in DB_INFERRED_PATHS and not has_persistence(ir):
        return False
    return True


def db_mapper_resource_enabled(ir: dict[str, Any]) -> bool:
    return has_persistence(ir)


def scan_template_placeholders(source: str) -> list[tuple[int, str]]:
    """扫描 Java 源码里残留的模板占位符，返回 ``(行号, 占位符)`` 列表。

    字符串字面量内的 ``${...}`` 是合法的 Spring 属性占位符（如
    ``ApolloConfig`` 里的 ``@Value("${adapter.socket.node-number:}")``），必须保留，
    因此先屏蔽字面量再匹配；占位符名限定为 ``[a-z][a-z0-9_]*``，避免把含点号/
    短横线的配置键当成模板变量。
    """
    findings: list[tuple[int, str]] = []
    for line_number, line in enumerate(source.splitlines(), start=1):
        masked = JAVA_STRING_LITERAL_RE.sub('""', line)
        for match in TEMPLATE_PLACEHOLDER_RE.finditer(masked):
            findings.append((line_number, match.group(0)))
    return findings