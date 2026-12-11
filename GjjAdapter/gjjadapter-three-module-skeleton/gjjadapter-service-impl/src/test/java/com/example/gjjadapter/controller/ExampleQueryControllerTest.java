package com.example.gjjadapter.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.example.gjjadapter.config.BusinessConstruct;
import com.example.gjjadapter.config.FilterConfig;
import com.example.gjjadapter.config.InMemoryRegionProfileRegistry;
import com.example.gjjadapter.config.RegionProfile;
import com.example.gjjadapter.constent.Const;
import com.example.gjjadapter.excep.BusinessException;
import com.example.gjjadapter.excep.ErrorCode;
import com.example.gjjadapter.filter.RequestFilter;
import com.example.gjjadapter.impl.ExampleQueryInteractImpl;
import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.manager.DownstreamClient;
import com.example.gjjadapter.manager.ExampleQueryManager;
import com.example.gjjadapter.manager.LocalSerialNoGenerator;
import com.example.gjjadapter.out.ExampleQueryResponse;
import com.example.gjjadapter.utils.MessageCodec;
import com.example.gjjadapter.utils.MessageCodecRegistry;
import com.example.gjjadapter.utils.crypto.CipherResult;
import com.example.gjjadapter.utils.crypto.CryptoConfig;
import com.example.gjjadapter.utils.crypto.CryptoPrimitives;
import com.example.gjjadapter.utils.crypto.CryptoProvider;
import com.example.gjjadapter.utils.crypto.StaticSm4EcbCryptoProvider;
import java.util.LinkedHashMap;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/**
 * 接口连通性测试：验证 ExampleQuery 入口从装配、边界加解密、报文编解码、
 * 交易路由、manager 编排到下游调用的完整链路，以及异常路径的标准响应。
 *
 * <p>说明：本类依赖真实装配类（{@code BusinessConstruct}），仅以下游客户端和报文编码器
 * 作为测试桩，用于校验链路连通性与配置映射是否生效。
 */
public class ExampleQueryControllerTest {

    private static final String REGION_ID = "EXAMPLE_REGION";

    private RegionProfile profile;
    private InMemoryRegionProfileRegistry profileRegistry;
    private StubMessageCodec codec;
    private MessageCodecRegistry codecs;
    private CryptoConfig cryptoConfig;
    private RecordingBackend backend;
    private CountingFilter filter;
    private ExampleQueryController controller;

    @BeforeEach
    public void setUp() {
        codec = new StubMessageCodec();
        cryptoConfig = new CryptoConfig(true, new ReversibleCryptoPrimitives());
        backend = new RecordingBackend();
        filter = new CountingFilter();
        assemble(exampleProfile());
    }

    /** 场景：加密开启时，请求解密、路由转发、下游映射与响应加密应全部贯通。 */
    @Test
    public void testExampleQueryThroughRouterReturnsEncryptedAndMappedResponse() {
        codec.decodeResult = exampleRequest();
        CryptoProvider provider = cryptoConfig.resolve(profile, Const.TX_A);
        CipherResult encryptedRequest = provider.encrypt("REQUEST_TEXT");

        TransportResponse response = controller.exampleQuery(transportRequest(
                REGION_ID, Const.TX_A, encryptedRequest.getSecret(), encryptedRequest.getMessage()));

        assertNull(response.getSecret(), "静态 SM4 方案回包不携带独立密钥");
        assertNotEquals("REQUEST_TEXT", response.getMessage(), "加密开启时回包正文应为密文");
        assertEquals("RESPONSE_TEXT",
                provider.decrypt(response.getSecret(), response.getMessage()),
                "回包密文应可被同一方案还原为编码器输出");
        assertEquals("REQUEST_TEXT", codec.lastDecodedText,
                "边界应先解密再交给 Codec");

        ExampleQueryResponse payload = codec.lastResponse();
        assertEquals("RESULT_VALUE", payload.getResultValue(), "响应字段映射应生效");
        assertEquals(ErrorCode.SUCCESS.getCode(), payload.getResponseCode(), "应返回统一成功码");
        assertEquals(ErrorCode.SUCCESS.getMessage(), payload.getResponseMessage(),
                "应返回统一成功描述");
        assertEquals("REQUEST_SERIAL", payload.getRequestSerialNo(), "请求流水应回传");

        assertEquals(1, backend.callCount, "下游应被调用一次");
        assertEquals("http://downstream.local/tx", backend.lastAddress, "应使用地区配置的下游地址");
        assertEquals(Const.TX_A, backend.lastTransactionCode, "应使用交易码调用下游");
        assertEquals("REFERENCE_VALUE", backend.lastRequest.get("externalReference"),
                "请求字段映射应生效");
        assertEquals("TARGET_CATEGORY", backend.lastRequest.get("externalCategory"),
                "码值映射应生效");
        assertEquals("2026-07-31", backend.lastRequest.get("externalDate"), "日期格式转换应生效");
        assertEquals(REGION_ID + '-' + Const.TX_A + "-1", backend.lastRequest.get("externalSerial"),
                "应生成并写入业务流水号");

        assertEquals(REGION_ID, codec.lastDecodedRequest.getRegionId(), "controller 应回填地区");
        assertEquals(Const.TX_A, codec.lastDecodedRequest.getTransactionCode(),
                "controller 应回填交易码");
        assertEquals(1, filter.beforeCount, "过滤器 before 应执行一次");
        assertEquals(1, filter.afterCount, "过滤器 after 应执行一次");
    }

    /** 场景：加密关闭时，直接旁路 manager 应明文返回且跳过 Interact 交易码校验。 */
    @Test
    public void testExampleQueryDirectReturnsPlaintextWhenEncryptionDisabled() {
        profile.setEncryptionEnabled(false);
        codec.decodeResult = exampleRequest();

        TransportResponse response = controller.exampleQueryDirect(
                transportRequest(REGION_ID, Const.TX_A, null, "REQUEST_TEXT"));

        assertNull(response.getSecret(), "明文直通不应携带密钥");
        assertEquals("RESPONSE_TEXT", response.getMessage(), "明文直通应返回编码器输出");
        assertEquals("REQUEST_TEXT", codec.lastDecodedText, "未加密时应直接使用请求正文");

        ExampleQueryResponse payload = codec.lastResponse();
        assertEquals("RESULT_VALUE", payload.getResultValue(), "响应字段映射应生效");
        assertEquals(ErrorCode.SUCCESS.getCode(), payload.getResponseCode(), "应返回统一成功码");
        assertEquals(REGION_ID + '-' + Const.TX_A + "-1", backend.lastRequest.get("externalSerial"),
                "应生成并写入业务流水号");
        assertEquals(1, filter.beforeCount, "过滤器 before 应执行一次");
        assertEquals(1, filter.afterCount, "过滤器 after 应执行一次");
    }

    /** 场景：缺少地区标识时应在进入路由与下游前被拦截，且不执行过滤器收尾。 */
    @Test
    public void testExampleQueryRejectsMissingRegionId() {
        codec.decodeResult = exampleRequest();

        BusinessException error = assertThrows(BusinessException.class,
                () -> controller.exampleQuery(transportRequest(null, Const.TX_A, null, "REQUEST_TEXT")));

        assertEquals(ErrorCode.INVALID_REQUEST, error.getErrorCode(), "应返回参数不完整错误码");
        assertEquals(0, backend.callCount, "信封校验失败不应调用下游");
        assertEquals(0, codec.decodeCount, "信封校验失败不应进入 Codec");
        assertEquals(1, filter.beforeCount, "过滤器 before 先于信封校验执行");
        assertEquals(0, filter.afterCount, "异常时应跳过过滤器 after");
    }

    /** 场景：请求信封为 null 时应被参数校验拦截。 */
    @Test
    public void testExampleQueryRejectsNullEnvelope() {
        BusinessException error = assertThrows(BusinessException.class, () -> controller.exampleQuery(null));

        assertEquals(ErrorCode.INVALID_REQUEST, error.getErrorCode(), "应返回参数不完整错误码");
        assertEquals(0, backend.callCount, "信封为空不应调用下游");
        assertEquals(1, filter.beforeCount, "过滤器 before 先于信封校验执行");
        assertEquals(0, filter.afterCount, "异常时应跳过过滤器 after");
    }

    /** 场景：报文正文缺失时应被信封校验拦截，不得进入 Codec。 */
    @Test
    public void testExampleQueryRejectsMissingBody() {
        BusinessException error = assertThrows(BusinessException.class,
                () -> controller.exampleQuery(transportRequest(REGION_ID, Const.TX_A, null, null)));

        assertEquals(ErrorCode.INVALID_REQUEST, error.getErrorCode(), "应返回参数不完整错误码");
        assertEquals(0, backend.callCount, "正文缺失不应调用下游");
        assertEquals(0, codec.decodeCount, "正文缺失不应进入 Codec");
        assertEquals(0, filter.afterCount, "异常时应跳过过滤器 after");
    }

    /** 场景：地区未注册时应明确失败，且不产生下游调用。 */
    @Test
    public void testExampleQueryRejectsUnknownRegion() {
        IllegalArgumentException error = assertThrows(IllegalArgumentException.class,
                () -> controller.exampleQuery(
                        transportRequest("UNKNOWN_REGION", Const.TX_A, null, "REQUEST_TEXT")));

        assertEquals("未配置地区: UNKNOWN_REGION", error.getMessage(), "应指出缺失的地区配置");
        assertEquals(0, backend.callCount, "地区未配置不应调用下游");
        assertEquals(0, codec.decodeCount, "地区未配置不应进入 Codec");
    }

    /** 场景：方法级路由交易码不匹配时应返回统一失败响应而非抛异常。 */
    @Test
    public void testExampleQueryReturnsInvalidRequestWhenTransactionCodeMismatch() {
        profile.setEncryptionEnabled(false);
        codec.decodeResult = exampleRequest();

        TransportResponse response = controller.exampleQuery(
                transportRequest(REGION_ID, "TX_B", null, "REQUEST_TEXT"));

        ExampleQueryResponse payload = codec.lastResponse();
        assertEquals(ErrorCode.INVALID_REQUEST.getCode(), payload.getResponseCode(),
                "交易码不匹配应返回参数错误");
        assertEquals("交易码与方法不匹配", payload.getResponseMessage(), "应返回具体不匹配原因");
        assertEquals("REQUEST_SERIAL", payload.getRequestSerialNo(), "失败响应仍应回传请求流水");
        assertEquals("RESPONSE_TEXT", response.getMessage(), "失败响应也应经编码器输出");
        assertEquals(0, backend.callCount, "交易码不匹配不应调用下游");
        assertEquals(1, filter.afterCount, "已捕获的失败仍应执行过滤器收尾");
    }

    /** 场景：报文无法解析时应抛出边界异常，且不执行过滤器收尾。 */
    @Test
    public void testExampleQueryRejectsUnparsableBody() {
        codec.decodeResult = null;

        BusinessException error = assertThrows(BusinessException.class,
                () -> controller.exampleQuery(transportRequest(REGION_ID, Const.TX_A, null, "REQUEST_TEXT")));

        assertEquals(ErrorCode.INVALID_REQUEST, error.getErrorCode(), "应返回参数不完整错误码");
        assertEquals("请求报文无法解析", error.getMessage(), "应指出报文解析失败");
        assertEquals(0, backend.callCount, "报文无法解析不应调用下游");
        assertEquals(1, filter.beforeCount, "过滤器 before 应先执行");
        assertEquals(0, filter.afterCount, "异常时应跳过过滤器 after");
    }

    /** 场景：下游运行时异常应被 Interact 模板转换为系统错误标准响应。 */
    @Test
    public void testExampleQueryConvertsDownstreamFailureToSystemErrorResponse() {
        profile.setEncryptionEnabled(false);
        codec.decodeResult = exampleRequest();
        backend.failure = new IllegalStateException("downstream boom");

        TransportResponse response = controller.exampleQuery(
                transportRequest(REGION_ID, Const.TX_A, null, "REQUEST_TEXT"));

        ExampleQueryResponse payload = codec.lastResponse();
        assertEquals(ErrorCode.SYSTEM_ERROR.getCode(), payload.getResponseCode(),
                "下游异常应转换为系统错误码");
        assertEquals(ErrorCode.SYSTEM_ERROR.getMessage(), payload.getResponseMessage(),
                "应返回统一系统错误描述");
        assertEquals("REQUEST_SERIAL", payload.getRequestSerialNo(), "失败响应仍应回传请求流水");
        assertEquals("RESPONSE_TEXT", response.getMessage(), "失败响应也应经编码器输出");
        assertEquals(1, backend.callCount, "下游应被尝试调用一次");
        assertEquals(1, filter.beforeCount, "过滤器 before 应执行一次");
        assertEquals(1, filter.afterCount, "异常被模板捕获后应执行过滤器收尾");
    }

    /** 场景：未配置可选的码值、日期、流水与响应映射时，应跳过对应写入而不报错。 */
    @Test
    public void testExampleQuerySkipsOptionalMappingsWhenNotConfigured() {
        RegionProfile minimal = new RegionProfile();
        minimal.setRegionId("MINIMAL_REGION");
        minimal.setEncryptionEnabled(false);
        minimal.setMessageFormat(StubMessageCodec.FORMAT);
        minimal.setDownstreamAddress("http://downstream.local/minimal");
        Map<String, String> requestMappings = new LinkedHashMap<>();
        requestMappings.put("referenceNo", "externalReference");
        minimal.putFieldMappings(Const.MAPPING_EXAMPLE_REQUEST, requestMappings);
        assemble(minimal);

        codec.decodeResult = exampleRequest();
        TransportResponse response = controller.exampleQuery(
                transportRequest("MINIMAL_REGION", Const.TX_A, null, "REQUEST_TEXT"));

        assertEquals("RESPONSE_TEXT", response.getMessage(), "应正常返回编码器输出");
        assertEquals("REFERENCE_VALUE", backend.lastRequest.get("externalReference"),
                "已配置的请求映射仍应生效");
        assertFalse(backend.lastRequest.containsKey("externalCategory"),
                "未配置码值目标字段时不应写入");
        assertFalse(backend.lastRequest.containsKey("externalDate"),
                "未配置日期目标字段时不应写入");
        assertFalse(backend.lastRequest.containsKey("externalSerial"),
                "未配置流水目标字段时不应写入");

        ExampleQueryResponse payload = codec.lastResponse();
        assertNull(payload.getResultValue(), "未配置响应映射时结果字段应为空");
        assertEquals(ErrorCode.SUCCESS.getCode(), payload.getResponseCode(),
                "未配置映射不影响成功码");
    }

    private void assemble(RegionProfile newProfile) {
        this.profile = newProfile;
        this.profileRegistry = new InMemoryRegionProfileRegistry().register(newProfile);
        this.codecs = new MessageCodecRegistry().register(codec);
        BusinessConstruct construct = new BusinessConstruct();
        ExampleQueryManager manager = construct.exampleQueryManager(
                profileRegistry, backend, new LocalSerialNoGenerator());
        ExampleQueryInteractImpl interact = construct.exampleQueryInteract(manager);
        this.controller = construct.exampleQueryController(
                profileRegistry, cryptoConfig, codecs, manager, interact, new FilterConfig().add(filter));
    }

    private static RegionProfile exampleProfile() {
        RegionProfile example = new RegionProfile();
        example.setRegionId(REGION_ID);
        example.setEncryptionEnabled(true);
        example.setStaticSm4Key("UNIT_TEST_SM4_KEY");
        example.setMessageFormat(StubMessageCodec.FORMAT);
        example.setDownstreamAddress("http://downstream.local/tx");
        example.putCryptoScheme(Const.TX_A, StaticSm4EcbCryptoProvider.SCHEME);

        Map<String, String> requestMappings = new LinkedHashMap<>();
        requestMappings.put("referenceNo", "externalReference");
        requestMappings.put("categoryCode", "externalCategory");
        example.putFieldMappings(Const.MAPPING_EXAMPLE_REQUEST, requestMappings);

        Map<String, String> responseMappings = new LinkedHashMap<>();
        responseMappings.put("remoteValue", "resultValue");
        example.putFieldMappings(Const.MAPPING_EXAMPLE_RESPONSE, responseMappings);
        example.putCodeMapping(Const.DIMENSION_CATEGORY, "SOURCE_CATEGORY", "TARGET_CATEGORY");
        example.putConfiguredValue(Const.CONFIG_CATEGORY_TARGET_FIELD, "externalCategory");
        example.putConfiguredValue(Const.CONFIG_SERIAL_TARGET_FIELD, "externalSerial");
        example.putConfiguredValue(Const.CONFIG_DATE_TARGET_FIELD, "externalDate");
        example.putConfiguredValue(Const.CONFIG_DATE_SOURCE_PATTERN, "yyyyMMdd");
        example.putConfiguredValue(Const.CONFIG_DATE_TARGET_PATTERN, "yyyy-MM-dd");
        return example;
    }

    private static ExampleQueryRequest exampleRequest() {
        ExampleQueryRequest request = new ExampleQueryRequest();
        request.setRequestSerialNo("REQUEST_SERIAL");
        request.setRequestDate("20260731");
        request.setReferenceNo("REFERENCE_VALUE");
        request.setCategoryCode("SOURCE_CATEGORY");
        return request;
    }

    private static TransportRequest transportRequest(
            String regionId, String transactionCode, String secret, String body) {
        TransportRequest request = new TransportRequest();
        request.setRegionId(regionId);
        request.setTransactionCode(transactionCode);
        request.setSecret(secret);
        request.setBody(body);
        return request;
    }

    private static final class StubMessageCodec implements MessageCodec {
        private static final String FORMAT = "JSON";
        private static final String RESPONSE_TEXT = "RESPONSE_TEXT";

        private ExampleQueryRequest decodeResult;
        private ExampleQueryRequest lastDecodedRequest;
        private String lastDecodedText;
        private int decodeCount;
        private Object lastEncoded;

        @Override
        public <T> T decode(String text, Class<T> type) {
            decodeCount++;
            lastDecodedText = text;
            if (decodeResult == null) {
                return null;
            }
            if (!type.isInstance(decodeResult)) {
                throw new IllegalArgumentException("测试 Codec 不支持类型 " + type.getName());
            }
            lastDecodedRequest = decodeResult;
            return type.cast(decodeResult);
        }

        @Override
        public String encode(Object value) {
            lastEncoded = value;
            return RESPONSE_TEXT;
        }

        @Override
        public String format() {
            return FORMAT;
        }

        private ExampleQueryResponse lastResponse() {
            assertTrue(lastEncoded instanceof ExampleQueryResponse,
                    "Codec 应收到 ExampleQueryResponse，实际=" + lastEncoded);
            return (ExampleQueryResponse) lastEncoded;
        }
    }

    private static final class ReversibleCryptoPrimitives implements CryptoPrimitives {
        @Override
        public String sm2Encrypt(String plain, String publicKey) {
            return reverse(plain);
        }

        @Override
        public String sm2Decrypt(String cipher, String privateKey) {
            return reverse(cipher);
        }

        @Override
        public String sm4Encrypt(String plain, String key) {
            return reverse(plain);
        }

        @Override
        public String sm4Decrypt(String cipher, String key) {
            return reverse(cipher);
        }

        @Override
        public String generateSessionKey(int byteLength) {
            return "SESSION_KEY";
        }

        private String reverse(String value) {
            return new StringBuilder(value).reverse().toString();
        }
    }

    private static final class RecordingBackend implements DownstreamClient {
        private int callCount;
        private String lastAddress;
        private String lastTransactionCode;
        private Map<String, Object> lastRequest;
        private RuntimeException failure;

        @Override
        public Map<String, Object> exchange(
                String address, String transactionCode, Map<String, Object> request) {
            callCount++;
            lastAddress = address;
            lastTransactionCode = transactionCode;
            lastRequest = new LinkedHashMap<>(request);
            if (failure != null) {
                throw failure;
            }
            Map<String, Object> response = new LinkedHashMap<>();
            response.put("remoteValue", "RESULT_VALUE");
            return response;
        }
    }

    private static final class CountingFilter implements RequestFilter {
        private int beforeCount;
        private int afterCount;

        @Override
        public void before(TransportRequest request) {
            beforeCount++;
        }

        @Override
        public void after(TransportRequest request, TransportResponse response) {
            afterCount++;
        }
    }
}