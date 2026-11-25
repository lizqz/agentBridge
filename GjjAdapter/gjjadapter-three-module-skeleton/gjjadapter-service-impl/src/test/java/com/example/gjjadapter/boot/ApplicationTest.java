package com.example.gjjadapter.boot;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.io.InputStream;
import java.net.Socket;
import java.util.Properties;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.web.server.LocalServerPort;
import org.springframework.context.ApplicationContext;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

/**
 * 启动连通性测试：验证 Spring 上下文可加载、内嵌 Web 容器可监听端口、
 * application.properties 可被正确解析与绑定。
 *
 * <p>说明：当前骨架工程的入口类（{@code ExampleQueryController} 等）为手工装配的 POJO，
 * 尚未声明 Spring MVC 端点，因此 HTTP 层断言以“Web 容器可应答请求”为连通性证据；
 * 接入 {@code @RestController} 后应在此类中追加对应的 MockMvc 端点用例。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
public class ApplicationTest {

    @LocalServerPort
    private int port;

    @Autowired
    private ApplicationContext applicationContext;

    @Autowired
    private Environment environment;

    @Autowired
    private TestRestTemplate restTemplate;

    @Value("${adapter.profile.source}")
    private String profileSource;

    @Value("${adapter.crypto.global-enabled}")
    private boolean globalCryptoEnabled;

    @Value("${adapter.socket.enabled}")
    private boolean socketEnabled;

    @Value("${cbirc.auth.token-ttl-hours}")
    private int tokenTtlHours;

    @Value("${cbirc.crypto.enabled}")
    private boolean cbircCryptoEnabled;

    @Value("${cbirc.crypto.allow-plaintext}")
    private boolean allowPlaintext;

    /** 场景：应用启动时 Spring 上下文应成功加载，并激活内嵌 Web 容器。 */
    @Test
    public void testContextLoadsAndEmbeddedWebServerStarts() {
        assertTrue(applicationContext instanceof ConfigurableApplicationContext,
                "启动后应得到可管理的应用上下文");
        ConfigurableApplicationContext context = (ConfigurableApplicationContext) applicationContext;
        assertTrue(context.isActive(), "应用上下文应处于激活状态");
        assertTrue(context.getStartupDate() > 0L, "应用上下文应有启动时间戳");
        assertTrue(port > 0, "内嵌 Web 容器应监听随机端口，实际端口=" + port);
    }

    /** 场景：application.properties 中的配置项应能被 Spring 解析并转换为对应类型。 */
    @Test
    public void testApplicationPropertiesAreResolvedIntoEnvironment() {
        assertEquals("", profileSource, "未配置环境变量时 profile 来源应为空字符串");
        assertFalse(globalCryptoEnabled, "全局加密开关默认应关闭");
        assertFalse(socketEnabled, "Socket 入口默认应关闭");
        assertEquals(12, tokenTtlHours, "token 有效期默认应为 12 小时");
        assertTrue(cbircCryptoEnabled, "金综网报文加密默认应开启");
        assertFalse(allowPlaintext, "默认不允许明文报文");

        assertEquals(Integer.valueOf(12),
                environment.getProperty("cbirc.auth.token-ttl-hours", Integer.class),
                "Environment 应能按 Integer 类型读取 token 有效期");
        assertEquals(Boolean.FALSE,
                environment.getProperty("adapter.socket.enabled", Boolean.class),
                "Environment 应能按 Boolean 类型读取 Socket 开关");
    }

    /** 场景：配置文件被打包进 classpath，且关键键与默认值未丢失。 */
    @Test
    public void testClasspathApplicationPropertiesDeclareExpectedKeys() throws IOException {
        ClassPathResource resource = new ClassPathResource("application.properties");
        assertTrue(resource.exists(), "application.properties 应位于 classpath 根目录");
        Properties properties = new Properties();
        try (InputStream input = resource.getInputStream()) {
            properties.load(input);
        }

        assertEquals("${ADAPTER_PROFILE_SOURCE:}",
                properties.getProperty("adapter.profile.source"),
                "profile 来源应支持环境变量覆盖且默认空值");
        assertEquals("${ADAPTER_CRYPTO_GLOBAL_ENABLED:false}",
                properties.getProperty("adapter.crypto.global-enabled"),
                "全局加密开关默认值应为 false");
        assertEquals("${ADAPTER_SOCKET_ENABLED:false}",
                properties.getProperty("adapter.socket.enabled"),
                "Socket 开关默认值应为 false");
        assertEquals("${CBIRC_TOKEN_TTL_HOURS:12}",
                properties.getProperty("cbirc.auth.token-ttl-hours"),
                "token 有效期默认值应为 12");
        assertEquals("${CBIRC_CRYPTO_ENABLED:true}",
                properties.getProperty("cbirc.crypto.enabled"),
                "金综网加密默认值应为 true");
        assertEquals("${CBIRC_CRYPTO_ALLOW_PLAINTEXT:false}",
                properties.getProperty("cbirc.crypto.allow-plaintext"),
                "明文放行默认值应为 false");
    }

    /** 场景：启动类的组件扫描范围必须覆盖适配器根包，否则装配会失效。 */
    @Test
    public void testSpringBootApplicationScansAdapterRootPackage() {
        SpringBootApplication annotation = Application.class.getAnnotation(SpringBootApplication.class);
        assertNotNull(annotation, "启动类必须声明 @SpringBootApplication");
        String[] scanBasePackages = annotation.scanBasePackages();
        assertEquals(1, scanBasePackages.length, "启动类应显式声明唯一扫描根包");
        assertEquals("com.example.gjjadapter", scanBasePackages[0],
                "扫描根包必须覆盖所有适配器实现");
    }

    /** 场景：内嵌 Web 容器应能接受 TCP 连接并经 DispatcherServlet 返回 HTTP 响应。 */
    @Test
    public void testEmbeddedWebServerAcceptsHttpRequest() {
        assertDoesNotThrow(() -> {
            try (Socket socket = new Socket("localhost", port)) {
                assertTrue(socket.isConnected(), "应能与内嵌容器建立 TCP 连接");
            }
        }, "内嵌 Web 容器端口应可建立 TCP 连接");

        ResponseEntity<String> response = restTemplate.getForEntity(
                "http://localhost:" + port + "/__connectivity_probe__", String.class);

        assertEquals(HttpStatus.NOT_FOUND, response.getStatusCode(),
                "未注册路径应由容器返回 404，而非连接失败或 500");
        assertTrue(response.getHeaders().getContentType().toString().contains("json"),
                "404 应答应由 Spring 错误处理链生成 JSON，实际 Content-Type="
                        + response.getHeaders().getContentType());
    }

    /** 场景：main 入口应真实启动应用，启动后能拿到激活的上下文并在关闭后释放。 */
    @Test
    public void testMainLaunchesApplicationSuccessfully() {
        ContextCaptor.reset();

        assertDoesNotThrow(
                () -> Application.main(new String[] {"--spring.main.web-application-type=none"}),
                "main 入口应能完成 Spring 上下文启动");

        ConfigurableApplicationContext launchedContext = ContextCaptor.getCapturedContext();
        assertNotNull(launchedContext, "启动完成后应捕获到应用上下文");
        assertTrue(launchedContext.isActive(), "main 启动的上下文应处于激活状态");

        launchedContext.close();
        assertFalse(launchedContext.isActive(), "关闭后上下文应停止激活");
    }
}