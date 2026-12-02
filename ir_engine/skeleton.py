"""Skeleton file inventory and IR-driven trimming rules.

This module is the single source of truth shared by the generator and the
validator: the generator writes exactly the files selected here, and the
validator expects exactly the same set. Keeping both sides on one selector
prevents the "generated but unexpected" and "expected but missing" drift.
"""

from __future__ import annotations

from typing import Any

#: (template_name, relative_posix_path_within_java_root, package_suffix)
IMPL_JAVA_FILES: tuple[tuple[str, str, str], ...] = (
    ("skeleton/boot_Application.java.tpl", "boot/Application.java", "boot"),
    ("skeleton/config_ApplicationConstruct.java.tpl", "config/ApplicationConstruct.java", "config"),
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
    ("skeleton/utils_crypto_CryptoBoundary.java.tpl", "utils/crypto/CryptoBoundary.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoConfig.java.tpl", "utils/crypto/CryptoConfig.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoPrimitives.java.tpl", "utils/crypto/CryptoPrimitives.java", "utils.crypto"),
    ("skeleton/utils_crypto_CryptoProvider.java.tpl", "utils/crypto/CryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_EnvelopeCryptoProvider.java.tpl", "utils/crypto/EnvelopeCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_GeneratedCryptoPrimitives.java.tpl", "utils/crypto/GeneratedCryptoPrimitives.java", "utils.crypto"),
    ("skeleton/utils_crypto_NoopCryptoProvider.java.tpl", "utils/crypto/NoopCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_StaticSm4EcbCryptoProvider.java.tpl", "utils/crypto/StaticSm4EcbCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_SymmetricCryptoProvider.java.tpl", "utils/crypto/SymmetricCryptoProvider.java", "utils.crypto"),
    ("skeleton/utils_crypto_Sm4EcbCodec.java.tpl", "utils/crypto/Sm4EcbCodec.java", "utils.crypto"),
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

#: Provider abstractions are only needed for the envelope scheme. A
#: STATIC_SM4_ECB project uses the Hutool-based ``Sm4EcbCodec`` utility class
#: instead, so these files are trimmed unless an envelope policy exists.
CRYPTO_PROVIDER_PATHS: frozenset[str] = frozenset(
    {
        "utils/crypto/CipherResult.java",
        "utils/crypto/CryptoBoundary.java",
        "utils/crypto/CryptoConfig.java",
        "utils/crypto/CryptoPrimitives.java",
        "utils/crypto/CryptoProvider.java",
        "utils/crypto/EnvelopeCryptoProvider.java",
        "utils/crypto/GeneratedCryptoPrimitives.java",
        "utils/crypto/NoopCryptoProvider.java",
        "utils/crypto/StaticSm4EcbCryptoProvider.java",
        "utils/crypto/SymmetricCryptoProvider.java",
    }
)
SM4_CODEC_PATH = "utils/crypto/Sm4EcbCodec.java"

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


def has_static_sm4(ir: dict[str, Any]) -> bool:
    return "STATIC_SM4_ECB" in crypto_schemes(ir)


def has_envelope_crypto(ir: dict[str, Any]) -> bool:
    return "ENVELOPE_SM2_SM4" in crypto_schemes(ir)


def has_any_crypto(ir: dict[str, Any]) -> bool:
    """True when any transaction declares a non-NONE cryptography scheme."""
    return bool(
        crypto_schemes(ir)
        & {"ENVELOPE_SM2_SM4", "STATIC_SM4_ECB", "SYMMETRIC", "ENVELOPE"}
    )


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
    if relative_posix == SM4_CODEC_PATH and not has_static_sm4(ir):
        return False
    return True


def db_java_file_enabled(relative_posix: str, ir: dict[str, Any]) -> bool:
    if relative_posix in DB_INFERRED_PATHS and not has_persistence(ir):
        return False
    return True


def db_mapper_resource_enabled(ir: dict[str, Any]) -> bool:
    return has_persistence(ir)