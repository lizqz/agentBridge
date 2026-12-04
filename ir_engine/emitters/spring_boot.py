"""Spring-flavoured emitter profile (Java 8 compatible stack).

Demonstrates the EmitterProfile SPI: Jackson annotations on DTOs and Spring
Web annotations on HTTP entry classes, with matching Maven dependencies.
Versions stay on the Java 8 compatible train (Spring Framework 5.3.x).
"""

from __future__ import annotations

import re
from typing import Any

from ir_engine.emitters.base import EmitterProfile, EntryAnnotationHooks
from ir_engine.rendering import (
    enum_pattern,
    field_enum_codes,
    field_is_fixed_length,
    format_hint_regex,
)

JACKSON_VERSION = "2.17.2"
SPRING_WEB_VERSION = "5.3.39"
BCPROV_VERSION = "1.78.1"
XSTREAM_VERSION = "1.4.20"
# Spring Boot 2.7.x is the last Java 8 compatible train.
SPRING_BOOT_VERSION = "2.7.18"


_CIPHERTEXT_ENCODINGS = ("HEX", "BASE64")
_SAFE_REFERENCE_NAME = re.compile(r"^[A-Za-z0-9_.\-/]+$")
#: 需要每报文 IV 的模式；ECB 不使用 IV。
IV_MODES = frozenset({"CBC", "GCM", "CFB", "OFB", "CTR"})


def _ciphertext_encoding_default(value: Any) -> str:
    """Return a YAML- and placeholder-safe default for ``ciphertext-encoding``.

    IR may carry a deployment reference object instead of a plain enum. The old
    code interpolated ``str(dict)`` into a plain YAML scalar, whose ``": "``
    breaks snakeyaml before Spring even starts. Only plain enum values or
    reference names made of safe characters may reach ``application.yml``.
    """
    if isinstance(value, dict):
        name = str(value.get("referenceName") or "").strip()
        return name if _SAFE_REFERENCE_NAME.match(name) else "HEX"
    text = str(value or "").strip().upper()
    return text if text in _CIPHERTEXT_ENCODINGS else "HEX"


def _crypto_yaml_lines(policies: list[Any], ciphertext_encoding: str) -> list[str]:
    """Render the ``adapter.crypto`` block consumed by ``config_ApplicationConstruct``.

    Every key must match a ``@Value`` placeholder one-for-one: a missing key
    leaves the secret blank, which only surfaces as a 500 from ``required()``
    once the switch is on. Emit only the keys the declared scheme family and
    payload ciphers actually read.
    """
    families: set[str] = set()
    ciphers: set[str] = set()
    modes: set[str] = set()
    for policy in policies:
        if not isinstance(policy, dict):
            continue
        scheme = str(policy.get("schemeId") or "").upper()
        if scheme in ("", "NONE"):
            continue
        families.add(scheme)
        algorithms = policy.get("algorithms") or {}
        if not isinstance(algorithms, dict):
            algorithms = {}
        cipher = str(algorithms.get("payloadCipher") or "").upper()
        if cipher and cipher != "NONE":
            ciphers.add(cipher)
        mode = str(algorithms.get("mode") or "").upper()
        if mode and mode != "NONE":
            modes.add(mode)
    if not families:
        return []

    envelope = bool(families & {"ENVELOPE", "ENVELOPE_SM2_SM4"})
    static_sm4 = "STATIC_SM4_ECB" in families
    # SYMMETRIC 未显式声明 payloadCipher 时，CryptoConfig 回落到 SM4。
    sm4_key = static_sm4 or "SM4" in ciphers or (
        "SYMMETRIC" in families and not ciphers
    )
    lines = [
        "  crypto:",
        f"    scheme: {sorted(families)[0]}",
        f'    ciphertext-encoding: "${{ADAPTER_CIPHERTEXT_ENCODING:{ciphertext_encoding}}}"',
    ]
    if envelope:
        lines += [
            "    peer-public-key: ${ADAPTER_SM2_PEER_PUBLIC_KEY:}",
            "    self-private-key: ${ADAPTER_SM2_SELF_PRIVATE_KEY:}",
        ]
    if sm4_key:
        lines.append("    static-sm4-key: ${ADAPTER_SM4_USER_KEY:}")
    if "AES" in ciphers:
        lines.append("    aes-key: ${ADAPTER_AES_KEY:}")
    if "TRIPLE_DES" in ciphers:
        lines.append("    des-ede-key: ${ADAPTER_DES_EDE_KEY:}")
    if modes & IV_MODES:
        lines.append("    iv: ${ADAPTER_CRYPTO_IV:}")
    return lines


def _application_yaml(ir: dict[str, Any]) -> str:
    """Render ``application.yml`` from the confirmed IR.

    The old constant defaulted to ``socket.enabled=true``, ``message-format:
    XML`` and ``charset: GBK`` for every project, which contradicted HTTP/JSON
    documents and produced socket wiring that the document never asked for.
    """
    communications = [
        item
        for item in (ir.get("communications") or [])
        if isinstance(item, dict)
    ]
    has_socket = any(
        str(item.get("entryType") or "").upper() == "SOCKET"
        for item in communications
    )
    has_http = any(
        str(item.get("entryType") or "").upper() == "HTTP"
        for item in communications
    )
    formats = sorted(
        {
            str(item.get("messageFormat"))
            for item in communications
            if item.get("messageFormat")
        }
    )
    charsets = sorted(
        {
            str(item.get("characterEncoding"))
            for item in communications
            if item.get("characterEncoding")
        }
    )
    message_format = formats[0] if formats else "JSON"
    charset = charsets[0] if charsets else "UTF-8"
    policies = (ir.get("cryptography") or {}).get("policies") or []
    has_crypto = any(
        str(policy.get("schemeId") or "").upper() not in ("", "NONE")
        for policy in policies
        if isinstance(policy, dict)
    )
    encryption_enabled = "true" if has_crypto else "false"
    web_type = "none" if has_socket and not has_http else "servlet"
    ciphertext_encodings = [
        policy.get("ciphertextEncoding")
        for policy in policies
        if isinstance(policy, dict) and policy.get("ciphertextEncoding")
    ]
    ciphertext_encoding = (
        _ciphertext_encoding_default(ciphertext_encodings[0])
        if ciphertext_encodings
        else "HEX"
    )

    lines = [
        "server:",
        "  port: ${ADAPTER_HTTP_PORT:8080}",
        "",
        "spring:",
        "  main:",
        f"    web-application-type: ${{ADAPTER_WEB_TYPE:{web_type}}}",
        "",
        "adapter:",
        "  region-id: ${ADAPTER_REGION_ID:default}",
        f"  charset: ${{ADAPTER_CHARSET:{charset}}}",
        f"  message-format: {message_format}",
    ]
    if has_crypto:
        lines.append(
            f"  encryption-enabled: ${{ADAPTER_CRYPTO_ENABLED:{encryption_enabled}}}"
        )
    lines += _crypto_yaml_lines(policies, ciphertext_encoding)
    if any(
        str(field.get("name") or "").casefold() == "token"
        for table in ir.get("fieldTables") or []
        for direction in ("requestFields", "responseFields")
        for field in table.get(direction) or []
        if isinstance(field, dict)
    ):
        lines += [
            "  token:",
            "    ttl-seconds: ${ADAPTER_TOKEN_TTL:3600}",
        ]
    if has_socket:
        lines += [
            "  socket:",
            "    enabled: ${ADAPTER_SOCKET_ENABLED:true}",
            "    port: ${ADAPTER_SOCKET_PORT:9000}",
            "    node-number: ${ADAPTER_SOCKET_NODE:}",
            "    timeout-seconds: ${ADAPTER_SOCKET_TIMEOUT:30}",
            "    # 帧布局由 IR 生成：header(16) + length(4, 大端) + data，短连接。",
            "    # 长度是否包含 header、节点号等歧义项在生成前通过 IR 确认。",
        ]
    lines += [
        "  downstream:",
        "    address: ${ADAPTER_DOWNSTREAM_ADDRESS:}",
        "",
    ]
    return "\n".join(lines)


def _validation_annotations(
    field_def: dict[str, Any],
) -> tuple[list[str], list[str]]:
    annotations: list[str] = []
    imports: list[str] = []
    type_info = field_def.get("type") or {}
    target = str(type_info.get("targetType") or "").upper()
    if field_def.get("required"):
        if target == "STRING":
            annotations.append("@NotBlank")
            imports.append("javax.validation.constraints.NotBlank")
        else:
            annotations.append("@NotNull")
            imports.append("javax.validation.constraints.NotNull")
    length = type_info.get("length")
    if target == "STRING" and isinstance(length, int) and length > 0:
        if field_is_fixed_length(field_def):
            # 定长字段按最小=最大约束，长度不符时由校验框架直接拒绝。
            annotations.append(f"@Size(min = {length}, max = {length})")
        else:
            annotations.append(f"@Size(max = {length})")
        imports.append("javax.validation.constraints.Size")
    pattern = _field_pattern(field_def, target)
    if pattern:
        annotations.append(f'@Pattern(regexp = "{_java_regex_literal(pattern)}")')
        imports.append("javax.validation.constraints.Pattern")
    note = str(field_def.get("note") or "")
    numeric = target in {"INTEGER", "LONG", "DECIMAL"}
    maximum = re.search(r"最大值为\s*(\d+)", note)
    if numeric and maximum:
        annotations.append(f"@Max({maximum.group(1)})")
        imports.append("javax.validation.constraints.Max")
    minimum = re.search(r"最小值为\s*(\d+)", note)
    if numeric and minimum:
        annotations.append(f"@Min({minimum.group(1)})")
        imports.append("javax.validation.constraints.Min")
    return annotations, imports


def _field_pattern(field_def: dict[str, Any], target: str) -> str | None:
    """字段取值正则：内联枚举优先，其次格式声明；同一字段只产出一个 @Pattern。"""
    enum_pattern_value = enum_pattern(field_enum_codes(field_def))
    if target == "STRING" and enum_pattern_value:
        return enum_pattern_value
    return format_hint_regex(str(field_def.get("formatHint") or ""))


def _java_regex_literal(regex: str) -> str:
    """Java 字符串里的反斜杠需要再次转义，否则 \\d 会被当成非法转义。"""
    return regex.replace("\\", "\\\\").replace('"', '\\"')


class SpringBootProfile(EmitterProfile):
    def __init__(self) -> None:
        # dataclass 字段必须通过 __init__ 赋值；子类类属性会被实例字段默认值遮蔽。
        super().__init__(
            name="spring-boot",
            template_subdir="spring-boot",
            template_overrides={
                "dto": "dto.java.tpl.j2",
                "entry": "entry.java.tpl",
                "entry_crypto": "entry_crypto.java.tpl",
                "crypto-message-advice": "crypto_message_advice.java.tpl",
                "manager": "manager.java.tpl",
                "interact": "interact.java.tpl",
            },
            layered=True,
            generate_entry_tests=True,
            token_support=True,
        )

    # -- Maven -------------------------------------------------------------

    def dependency_management_xml(self, project: dict[str, Any]) -> str:
        return f"""    <dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>com.fasterxml.jackson</groupId>
                <artifactId>jackson-bom</artifactId>
                <version>{JACKSON_VERSION}</version>
                <type>pom</type>
                <scope>import</scope>
            </dependency>
            <dependency>
                <groupId>org.springframework</groupId>
                <artifactId>spring-framework-bom</artifactId>
                <version>{SPRING_WEB_VERSION}</version>
                <type>pom</type>
                <scope>import</scope>
            </dependency>
            <dependency>
                <groupId>org.springframework.boot</groupId>
                <artifactId>spring-boot-dependencies</artifactId>
                <version>{SPRING_BOOT_VERSION}</version>
                <type>pom</type>
                <scope>import</scope>
            </dependency>
            <dependency>
                <groupId>org.bouncycastle</groupId>
                <artifactId>bcprov-jdk15to18</artifactId>
                <version>{BCPROV_VERSION}</version>
            </dependency>
        </dependencies>
    </dependencyManagement>"""

    def module_dependency_xml(
        self,
        module_key: str,
        project: dict[str, Any],
        *,
        ir: dict[str, Any] | None = None,
    ) -> str:
        if module_key == "api":
            dependencies = (
                "        <dependency>\n"
                "            <groupId>com.fasterxml.jackson.core</groupId>\n"
                "            <artifactId>jackson-annotations</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>javax.validation</groupId>\n"
                "            <artifactId>validation-api</artifactId>\n"
                "        </dependency>"
            )
            formats = {
                str(item.get("messageFormat") or "JSON").upper()
                for item in (ir or {}).get("communications") or []
                if isinstance(item, dict)
            }
            if "XML" in formats:
                dependencies += (
                    "\n        <dependency>\n"
                    "            <groupId>com.fasterxml.jackson.dataformat</groupId>\n"
                    "            <artifactId>jackson-dataformat-xml</artifactId>\n"
                    "        </dependency>"
                )
            return dependencies
        if module_key == "impl":
            dependencies = (
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-web</artifactId>\n"
                "            <exclusions>\n"
                "                <exclusion>\n"
                "                    <groupId>org.springframework.boot</groupId>\n"
                "                    <artifactId>spring-boot-starter-logging</artifactId>\n"
                "                </exclusion>\n"
                "            </exclusions>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-validation</artifactId>\n"
                "            <exclusions>\n"
                "                <exclusion>\n"
                "                    <groupId>org.springframework.boot</groupId>\n"
                "                    <artifactId>spring-boot-starter-logging</artifactId>\n"
                "                </exclusion>\n"
                "            </exclusions>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-log4j2</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>com.fasterxml.jackson.core</groupId>\n"
                "            <artifactId>jackson-databind</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework</groupId>\n"
                "            <artifactId>spring-web</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-test</artifactId>\n"
                "            <scope>test</scope>\n"
                "            <exclusions>\n"
                "                <exclusion>\n"
                "                    <groupId>org.springframework.boot</groupId>\n"
                "                    <artifactId>spring-boot-starter-logging</artifactId>\n"
                "                </exclusion>\n"
                "            </exclusions>\n"
                "        </dependency>"
            )
            policies = ((ir or {}).get("cryptography") or {}).get("policies") or []
            schemes = {
                str(policy.get("schemeId") or "").upper()
                for policy in policies
                if isinstance(policy, dict)
            }
            if schemes & {
                "STATIC_SM4_ECB",
                "ENVELOPE_SM2_SM4",
                "SYMMETRIC",
                "ENVELOPE",
            }:
                dependencies += (
                    "\n        <dependency>\n"
                    "            <groupId>org.bouncycastle</groupId>\n"
                    "            <artifactId>bcprov-jdk15to18</artifactId>\n"
                    "        </dependency>"
                )
            formats = {
                str(item.get("messageFormat") or "JSON").upper()
                for item in (ir or {}).get("communications") or []
                if isinstance(item, dict)
            }
            if "XML" in formats:
                dependencies += (
                    "\n        <dependency>\n"
                    "            <groupId>com.fasterxml.jackson.dataformat</groupId>\n"
                    "            <artifactId>jackson-dataformat-xml</artifactId>\n"
                    "        </dependency>"
                )
            return dependencies
        return ""

    def scaffold_resource_overrides(
        self,
        *,
        ir: dict[str, Any] | None = None,
        project: dict[str, Any] | None = None,
    ) -> dict[str, str | None]:
        return {
            "application.properties": None,
            "application.yml": _application_yaml(ir or {}),
        }

    def module_build_xml(self, module_key: str, project: dict[str, Any]) -> str:
        if module_key != "impl":
            return ""
        main_class = f"{project['basePackage']}.boot.Application"
        return (
            "    <build>\n"
            "        <plugins>\n"
            "            <plugin>\n"
            "                <groupId>org.springframework.boot</groupId>\n"
            "                <artifactId>spring-boot-maven-plugin</artifactId>\n"
            f"                <version>{SPRING_BOOT_VERSION}</version>\n"
            "                <configuration>\n"
            f"                    <mainClass>{main_class}</mainClass>\n"
            "                </configuration>\n"
            "            </plugin>\n"
            "        </plugins>\n"
            "    </build>"
        )

    # -- Java annotations --------------------------------------------------

    def dto_class_annotations(
        self, message_format: str = "JSON", class_name: str = ""
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if str(message_format or "JSON").upper() == "XML":
            alias = class_name or "Request"
            return (
                (
                    f'@JacksonXmlRootElement(localName = "{alias}")',
                    "@JsonIgnoreProperties(ignoreUnknown = true)",
                ),
                (
                    "com.fasterxml.jackson.dataformat.xml.annotation.JacksonXmlRootElement",
                    "com.fasterxml.jackson.annotation.JsonIgnoreProperties",
                ),
            )
        return (
            ("@JsonIgnoreProperties(ignoreUnknown = true)",),
            ("com.fasterxml.jackson.annotation.JsonIgnoreProperties",),
        )

    def dto_field_annotations(
        self, field_def: dict[str, Any], message_format: str = "JSON"
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        name = field_def["name"]
        if str(message_format or "JSON").upper() == "XML":
            # XML 元素名必须与文档一致；decision 阶段改名后由 documentName 兜底。
            name = str(field_def.get("documentName") or name)
            annotations = [f'@JacksonXmlProperty(localName = "{name}")']
            imports = [
                "com.fasterxml.jackson.dataformat.xml.annotation.JacksonXmlProperty"
            ]
            field_type = field_def.get("type")
            if (
                isinstance(field_type, dict)
                and str(field_type.get("targetType") or "").upper() == "ARRAY"
            ):
                annotations.append("@JacksonXmlElementWrapper(useWrapping = false)")
                imports.append(
                    "com.fasterxml.jackson.dataformat.xml.annotation.JacksonXmlElementWrapper"
                )
        else:
            required = "true" if field_def.get("required") else "false"
            annotations = [
                f'@JsonProperty(value = "{name}", required = {required})'
            ]
            imports = ["com.fasterxml.jackson.annotation.JsonProperty"]
        validation_annotations, validation_imports = _validation_annotations(
            field_def
        )
        annotations.extend(validation_annotations)
        imports.extend(validation_imports)
        return tuple(annotations), tuple(imports)

    def entry_annotations(
        self,
        entry_type: str,
        communication: dict[str, Any],
        transaction: dict[str, Any],
    ) -> EntryAnnotationHooks:
        if entry_type != "HTTP":
            return EntryAnnotationHooks()
        http = communication.get("http", {})
        class_annotations = ["@RestController"]
        imports = [
            "org.springframework.web.bind.annotation.RestController",
            "org.springframework.web.bind.annotation.PostMapping",
            "org.springframework.web.bind.annotation.RequestBody",
        ]
        method_annotations: list[str] = []
        endpoint = http.get("endpointPath")
        if endpoint:
            consumes = http.get("contentType")
            if consumes:
                method_annotations.append(
                    f'@PostMapping(value = "{endpoint}", consumes = "{consumes}")'
                )
            else:
                method_annotations.append(f'@PostMapping("{endpoint}")')
        return EntryAnnotationHooks(
            class_annotations=tuple(class_annotations),
            method_annotations=tuple(method_annotations),
            extra_imports=tuple(imports),
            parameter_annotations=("@RequestBody",),
        )
