"""Spring-flavoured emitter profile (Java 8 compatible stack).

Demonstrates the EmitterProfile SPI: Jackson annotations on DTOs and Spring
Web annotations on HTTP entry classes, with matching Maven dependencies.
Versions stay on the Java 8 compatible train (Spring Framework 5.3.x).
"""

from __future__ import annotations

from typing import Any

from ir_engine.emitters.base import EmitterProfile, EntryAnnotationHooks

JACKSON_VERSION = "2.17.2"
SPRING_WEB_VERSION = "5.3.39"
# Spring Boot 2.7.x is the last Java 8 compatible train.
SPRING_BOOT_VERSION = "2.7.18"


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
    encryption_enabled = "true" if policies else "false"
    web_type = "none" if has_socket and not has_http else "servlet"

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
        f"  encryption-enabled: ${{ADAPTER_CRYPTO_ENABLED:{encryption_enabled}}}",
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


class SpringBootProfile(EmitterProfile):
    def __init__(self) -> None:
        # dataclass 字段必须通过 __init__ 赋值；子类类属性会被实例字段默认值遮蔽。
        super().__init__(
            name="spring-boot",
            template_subdir="spring-boot",
            template_overrides={
                "dto": "dto.java.tpl.j2",
                "entry": "entry.java.tpl",
                "manager": "manager.java.tpl",
                "interact": "interact.java.tpl",

            },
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
        </dependencies>
    </dependencyManagement>"""

    def module_dependency_xml(
        self, module_key: str, project: dict[str, Any]
    ) -> str:
        if module_key == "api":
            return (
                "        <dependency>\n"
                "            <groupId>com.fasterxml.jackson.core</groupId>\n"
                "            <artifactId>jackson-annotations</artifactId>\n"
                "        </dependency>"
            )
        if module_key == "impl":
            return (
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-web</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-validation</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>com.fasterxml.jackson.core</groupId>\n"
                "            <artifactId>jackson-databind</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-test</artifactId>\n"
                "            <scope>test</scope>\n"
                "        </dependency>"
            )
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
            "                <configuration>\n"
            f"                    <mainClass>{main_class}</mainClass>\n"
            "                </configuration>\n"
            "            </plugin>\n"
            "        </plugins>\n"
            "    </build>"
        )

    # -- Java annotations --------------------------------------------------

    def dto_class_annotations(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return (
            ("@JsonIgnoreProperties(ignoreUnknown = true)",),
            ("com.fasterxml.jackson.annotation.JsonIgnoreProperties",),
        )

    def dto_field_annotations(
        self, field_def: dict[str, Any]
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        name = field_def["name"]
        required = "true" if field_def.get("required") else "false"
        return (
            (f'@JsonProperty(value = "{name}", required = {required})',),
            ("com.fasterxml.jackson.annotation.JsonProperty",),
        )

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
