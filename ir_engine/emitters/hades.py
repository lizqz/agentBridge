"""CZB hades framework emitter profile.

The skeleton follows the internal ``zjbgjj-app`` reference project:

* Maven parent ``com.czb:hades:1.5.9`` and the ``-app`` / ``-db`` /
  ``-service-api`` / ``-service-impl`` module layout.
* ``CommRequest`` / ``CommResponse`` extend
  ``com.czb.hades.common.bean.BaseRequest`` / ``BaseResponse``.
* Apollo + Dubbo enabled ``Application`` and hades style resources.

DTO annotations stay identical to the spring-boot profile: the framework does
not require a separate annotation set, and the document-driven Jackson /
validation annotations must remain authoritative.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from ir_engine import skeleton
from ir_engine.emitters.spring_boot import SpringBootProfile

HADES_VERSION = "1.5.9"
HADES_VALIDATOR_VERSION = "1.0.19"
LOG4J2_VERSION = "2.17.0"
SNAPSHOT_REPOSITORY = (
    "http://203.3.233.25:8081/nexus/content/repositories/snapshots"
)
RELEASE_REPOSITORY = "http://203.3.233.25:8081/nexus/content/repositories/releases"


def _has_xml(ir: dict[str, Any] | None) -> bool:
    return any(
        str(item.get("messageFormat") or "").upper() == "XML"
        for item in (ir or {}).get("communications") or []
        if isinstance(item, dict)
    )


def _has_crypto(ir: dict[str, Any] | None) -> bool:
    policies = ((ir or {}).get("cryptography") or {}).get("policies") or []
    schemes = {
        str(policy.get("schemeId") or "").upper()
        for policy in policies
        if isinstance(policy, dict)
    }
    return bool(
        schemes
        & {"STATIC_SM4_ECB", "ENVELOPE_SM2_SM4", "SYMMETRIC", "ENVELOPE"}
    )


class HadesProfile(SpringBootProfile):
    def __init__(self) -> None:
        # 跳过 SpringBootProfile.__init__，直接以 hades 能力初始化 dataclass。
        super(SpringBootProfile, self).__init__(
            name="hades",
            template_subdir="hades",
            # 公共设施模板（统一异常出口、脱敏日志）复用 spring-boot 画像，
            # 避免每个派生画像各自维护一份完全相同的模板。
            template_fallback_subdirs=("spring-boot",),
            template_overrides={
                "root-pom": "root-pom.xml.tpl",
                "module-pom": "module-pom.xml.tpl",
                "entry": "entry.java.tpl",
                "manager": "manager.java.tpl",
                "interact": "interact.java.tpl",
            },
            layered=True,
            request_base_class="CommRequest",
            response_base_class="CommResponse",
            request_base_extends="com.czb.hades.common.bean.BaseRequest",
            response_base_extends="com.czb.hades.common.bean.BaseResponse",
            generate_entry_tests=False,
            token_support=False,
            minimal_skeleton=True,
            root_artifact_suffix="-app",
            project_version="1.0.0",
        )

    # -- Maven -------------------------------------------------------------

    def dependency_management_xml(self, project: dict[str, Any]) -> str:
        # hades 父 POM 统一管理 Spring Boot / Jackson / MyBatis 等版本。
        return ""

    def module_properties_xml(
        self, module_key: str, project: dict[str, Any]
    ) -> str:
        if module_key == "db":
            return (
                "    <properties>\n"
                "        <targetJavaProject>${basedir}/src/main/java</targetJavaProject>\n"
                "        <mysqljarlocation>${user.home}/.m2/repository</mysqljarlocation>\n"
                "    </properties>"
            )
        if module_key == "impl":
            return (
                "    <properties>\n"
                "        <java.version>1.8</java.version>\n"
                "        <maven.skipTests>true</maven.skipTests>\n"
                "    </properties>"
            )
        return ""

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
                "            <groupId>com.czb</groupId>\n"
                "            <artifactId>hades-common</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>com.czb</groupId>\n"
                f"            <artifactId>hades-validator</artifactId>\n"
                f"            <version>{HADES_VALIDATOR_VERSION}</version>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>com.fasterxml.jackson.core</groupId>\n"
                "            <artifactId>jackson-annotations</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>javax.validation</groupId>\n"
                "            <artifactId>validation-api</artifactId>\n"
                "        </dependency>"
            )
            if _has_xml(ir):
                dependencies += (
                    "\n        <dependency>\n"
                    "            <groupId>com.fasterxml.jackson.dataformat</groupId>\n"
                    "            <artifactId>jackson-dataformat-xml</artifactId>\n"
                    "        </dependency>"
                )
            return dependencies
        if module_key == "db":
            return (
                "        <dependency>\n"
                "            <groupId>com.czb</groupId>\n"
                "            <artifactId>hades-db</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>junit</groupId>\n"
                "            <artifactId>junit</artifactId>\n"
                "        </dependency>"
            )
        if module_key == "impl":
            dependencies = (
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter</artifactId>\n"
                "            <exclusions>\n"
                "                <exclusion>\n"
                "                    <groupId>org.springframework.boot</groupId>\n"
                "                    <artifactId>spring-boot-starter-logging</artifactId>\n"
                "                </exclusion>\n"
                "            </exclusions>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-web</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-aop</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>com.czb</groupId>\n"
                "            <artifactId>hades-rpc</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>mysql</groupId>\n"
                "            <artifactId>mysql-connector-java</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>com.ibm.db2</groupId>\n"
                "            <artifactId>db2jcc4</artifactId>\n"
                "        </dependency>\n"
                "        <dependency>\n"
                "            <groupId>org.springframework.boot</groupId>\n"
                "            <artifactId>spring-boot-starter-test</artifactId>\n"
                "            <scope>test</scope>\n"
                "        </dependency>"
            )
            # XmlUtil（Jackson 版）在 SOCKET/XML 入口均会生成，impl 需保证 jackson 依赖可用。
            if skeleton.has_xml_entry(ir or {}):
                dependencies += (
                    "\n        <dependency>\n"
                    "            <groupId>com.fasterxml.jackson.dataformat</groupId>\n"
                    "            <artifactId>jackson-dataformat-xml</artifactId>\n"
                    "        </dependency>"
                )
            if _has_crypto(ir):
                dependencies += (
                    "\n        <dependency>\n"
                    "            <groupId>org.bouncycastle</groupId>\n"
                    "            <artifactId>bcprov-jdk15to18</artifactId>\n"
                    "        </dependency>"
                )
            return dependencies
        return ""

    def module_build_xml(self, module_key: str, project: dict[str, Any]) -> str:
        if module_key == "db":
            return (
                "    <build>\n"
                "        <plugins>\n"
                "            <plugin>\n"
                "                <groupId>org.apache.maven.plugins</groupId>\n"
                "                <artifactId>maven-compiler-plugin</artifactId>\n"
                "                <configuration>\n"
                "                    <source>1.8</source>\n"
                "                    <target>1.8</target>\n"
                "                    <encoding>UTF-8</encoding>\n"
                "                </configuration>\n"
                "            </plugin>\n"
                "            <plugin>\n"
                "                <groupId>org.apache.maven.plugins</groupId>\n"
                "                <artifactId>maven-surefire-plugin</artifactId>\n"
                "                <configuration>\n"
                "                    <skipTests>true</skipTests>\n"
                "                </configuration>\n"
                "            </plugin>\n"
                "            <plugin>\n"
                "                <groupId>org.mybatis.generator</groupId>\n"
                "                <artifactId>mybatis-generator-maven-plugin</artifactId>\n"
                "                <version>${mybatis.generator.version}</version>\n"
                "                <configuration>\n"
                "                    <configurationFile>src/test/resources/generatorConfig.xml</configurationFile>\n"
                "                    <verbose>true</verbose>\n"
                "                    <overwrite>true</overwrite>\n"
                "                </configuration>\n"
                "                <dependencies>\n"
                "                    <dependency>\n"
                "                        <groupId>org.mybatis.generator</groupId>\n"
                "                        <artifactId>mybatis-generator-core</artifactId>\n"
                "                        <version>${mybatis.generator.version}</version>\n"
                "                    </dependency>\n"
                "                    <dependency>\n"
                "                        <groupId>tk.mybatis</groupId>\n"
                "                        <artifactId>mapper</artifactId>\n"
                "                        <version>${tk.mybatis.version}</version>\n"
                "                    </dependency>\n"
                "                </dependencies>\n"
                "            </plugin>\n"
                "        </plugins>\n"
                "    </build>"
            )
        if module_key != "impl":
            return ""
        main_class = f"{project['basePackage']}.boot.Application"
        return (
            "    <build>\n"
            "        <plugins>\n"
            "            <plugin>\n"
            "                <groupId>org.apache.maven.plugins</groupId>\n"
            "                <artifactId>maven-compiler-plugin</artifactId>\n"
            "                <configuration>\n"
            "                    <source>${java.version}</source>\n"
            "                    <target>${java.version}</target>\n"
            "                    <encoding>UTF-8</encoding>\n"
            "                </configuration>\n"
            "            </plugin>\n"
            "            <plugin>\n"
            "                <groupId>org.apache.maven.plugins</groupId>\n"
            "                <artifactId>maven-surefire-plugin</artifactId>\n"
            "                <configuration>\n"
            "                    <skipTests>${maven.skipTests}</skipTests>\n"
            "                </configuration>\n"
            "            </plugin>\n"
            "            <plugin>\n"
            "                <groupId>org.apache.maven.plugins</groupId>\n"
            "                <artifactId>maven-source-plugin</artifactId>\n"
            "                <configuration>\n"
            "                    <attach>true</attach>\n"
            "                </configuration>\n"
            "                <executions>\n"
            "                    <execution>\n"
            "                        <phase>package</phase>\n"
            "                        <goals>\n"
            "                            <goal>jar</goal>\n"
            "                        </goals>\n"
            "                    </execution>\n"
            "                </executions>\n"
            "            </plugin>\n"
            "            <plugin>\n"
            "                <groupId>org.jacoco</groupId>\n"
            "                <artifactId>jacoco-maven-plugin</artifactId>\n"
            "                <version>0.8.5</version>\n"
            "                <executions>\n"
            "                    <execution>\n"
            "                        <id>pre-test</id>\n"
            "                        <goals>\n"
            "                            <goal>prepare-agent</goal>\n"
            "                        </goals>\n"
            "                    </execution>\n"
            "                    <execution>\n"
            "                        <id>post-test</id>\n"
            "                        <phase>test</phase>\n"
            "                        <goals>\n"
            "                            <goal>report</goal>\n"
            "                        </goals>\n"
            "                    </execution>\n"
            "                </executions>\n"
            "            </plugin>\n"
            "            <plugin>\n"
            "                <groupId>org.springframework.boot</groupId>\n"
            "                <artifactId>spring-boot-maven-plugin</artifactId>\n"
            "                <configuration>\n"
            f"                    <mainClass>{main_class}</mainClass>\n"
            "                </configuration>\n"
            "                <executions>\n"
            "                    <execution>\n"
            "                        <goals>\n"
            "                            <goal>repackage</goal>\n"
            "                        </goals>\n"
            "                    </execution>\n"
            "                </executions>\n"
            "            </plugin>\n"
            "        </plugins>\n"
            "    </build>"
        )

    # -- Resources ---------------------------------------------------------

    def scaffold_resource_overrides(
        self,
        *,
        ir: dict[str, Any] | None = None,
        project: dict[str, Any] | None = None,
    ) -> dict[str, str | None]:
        app_name = str((project or {}).get("modulePrefix") or "adapter")
        if skeleton.requires_full_skeleton(ir or {}):
            # SOCKET/XML 复用完整运行时骨架，保留其 application.yml / job.xml。
            return {}
        return {
            "application.yml": None,
            "job.xml": None,
            "application.properties": (
                "# Apollo 配置中心\n"
                "app.id=${APP_ID:" + app_name + "}\n"
                "apollo.bootstrap.enabled=${APOLLO_BOOTSTRAP_ENABLED:true}\n"
                "apollo.bootstrap.namespaces=${APOLLO_NAMESPACES:application}\n"
                "apollo.meta=${APOLLO_META:}\n"
                "\n"
                "# 应用与端口\n"
                "spring.application.name=" + app_name + "\n"
                "server.port=${SERVER_PORT:8080}\n"
                "\n"
                "# MyBatis\n"
                "mybatis.config-location=classpath:mybatis-config.xml\n"
                "mybatis.mapper-locations=classpath*:mapper/**/*.xml\n"
            ),
            "log4j2.xml": (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<Configuration status="WARN">\n'
                "    <Properties>\n"
                '        <Property name="LOG_PATH">${sys:LOG_PATH:-logs}</Property>\n'
                '        <Property name="LOG_PATTERN">%d{yyyy-MM-dd HH:mm:ss.SSS} [%t] %-5level %logger{36} - %msg%n</Property>\n'
                "    </Properties>\n"
                "    <Appenders>\n"
                '        <Console name="Console" target="SYSTEM_OUT">\n'
                '            <PatternLayout pattern="${LOG_PATTERN}"/>\n'
                "        </Console>\n"
                '        <RollingFile name="RollingFile" fileName="${LOG_PATH}/' + app_name + '-service-impl.log"\n'
                '                     filePattern="${LOG_PATH}/' + app_name + '-service-impl-%d{yyyy-MM-dd}-%i.log.gz">\n'
                '            <PatternLayout pattern="${LOG_PATTERN}"/>\n'
                "            <Policies>\n"
                "                <TimeBasedTriggeringPolicy/>\n"
                '                <SizeBasedTriggeringPolicy size="50 MB"/>\n'
                "            </Policies>\n"
                '            <DefaultRolloverStrategy max="10"/>\n'
                "        </RollingFile>\n"
                "    </Appenders>\n"
                "    <Loggers>\n"
                '        <Root level="INFO">\n'
                '            <AppenderRef ref="Console"/>\n'
                '            <AppenderRef ref="RollingFile"/>\n'
                "        </Root>\n"
                "    </Loggers>\n"
                "</Configuration>\n"
            ),
            "mybatis-config.xml": (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE configuration PUBLIC "-//mybatis.org//DTD Config 3.0//EN" '
                '"http://mybatis.org/dtd/mybatis-3-config.dtd">\n'
                "<configuration>\n"
                "    <plugins>\n"
                '        <plugin interceptor="com.czb.hades.db.interceptor.SqlLogInterceptor"/>\n'
                '        <plugin interceptor="com.github.pagehelper.PageInterceptor">\n'
                '            <property name="helperDialect" value="mysql"/>\n'
                '            <property name="reasonable" value="true"/>\n'
                "        </plugin>\n"
                "    </plugins>\n"
                "</configuration>\n"
            ),
            "appCtxProvider-dubbo.xml": (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<beans xmlns="http://www.springframework.org/schema/beans"\n'
                '       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
                '       xmlns:dubbo="http://code.alibabatech.com/schema/dubbo"\n'
                '       xsi:schemaLocation="http://www.springframework.org/schema/beans '
                'http://www.springframework.org/schema/beans/spring-beans.xsd '
                'http://code.alibabatech.com/schema/dubbo '
                'http://code.alibabatech.com/schema/dubbo/dubbo.xsd">\n'
                f'    <dubbo:annotation package="{str((project or {}).get("basePackage") or "")}"/>\n'
                "</beans>\n"
            ),
        }

    def extra_module_files(
        self,
        *,
        module_key: str,
        ir: dict[str, Any] | None = None,
        project: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        base_package = str((project or {}).get("basePackage") or "")
        app_name = str((project or {}).get("modulePrefix") or "adapter")
        if module_key == "impl":
            return {
                "src/main/resources/META-INF/app.properties": (
                    f"app.id={app_name}\napp.name={app_name}\n"
                ),
                "src/test/java/"
                + base_package.replace(".", "/")
                + "/BaseTest.java": (
                    f"package {base_package};\n\n"
                    "import org.junit.Test;\n"
                    "import org.junit.runner.RunWith;\n"
                    "import org.springframework.boot.test.context.SpringBootTest;\n"
                    "import org.springframework.test.context.junit4.SpringRunner;\n\n"
                    "/** 单元测试基类；启动完整 Spring 容器。 */\n"
                    "@RunWith(SpringRunner.class)\n"
                    f"@SpringBootTest(classes = {base_package}.boot.Application.class)\n"
                    "public class BaseTest {\n\n"
                    "    @Test\n"
                    "    public void contextLoads() {\n"
                    "    }\n"
                    "}\n"
                ),
            }
        if module_key == "db":
            return {
                "src/test/resources/generatorConfig.xml": (
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<generatorConfiguration>\n'
                    "    <!-- TODO(接入): 填写数据源、目标 schema、表名与生成包。 -->\n"
                    "</generatorConfiguration>\n"
                )
            }
        return {}

    # -- Java annotations --------------------------------------------------

    def entry_annotations(
        self,
        entry_type: str,
        communication: dict[str, Any],
        transaction: dict[str, Any],
    ) -> Any:
        hooks = super().entry_annotations(entry_type, communication, transaction)
        # hades Controller 使用表单绑定，不声明 @RequestBody / consumes。
        method_annotations: list[str] = []
        for annotation in hooks.method_annotations:
            if annotation.startswith("@PostMapping"):
                match = re.search(r'value\s*=\s*"([^"]*)"', annotation)
                path = match.group(1) if match else ""
                method_annotations.append(f'@PostMapping(value = "{path}")')
            else:
                method_annotations.append(annotation)
        return replace(
            hooks,
            method_annotations=tuple(method_annotations),
            parameter_annotations=(),
            extra_imports=tuple(
                item
                for item in hooks.extra_imports
                if item
                != "org.springframework.web.bind.annotation.RequestBody"
            ),
        )
