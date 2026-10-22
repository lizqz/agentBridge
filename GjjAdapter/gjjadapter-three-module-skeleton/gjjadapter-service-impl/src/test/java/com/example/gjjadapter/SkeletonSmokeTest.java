package com.example.gjjadapter;

import com.example.gjjadapter.config.BusinessConstruct;
import com.example.gjjadapter.config.FilterConfig;
import com.example.gjjadapter.config.InMemoryRegionProfileRegistry;
import com.example.gjjadapter.config.RegionProfile;
import com.example.gjjadapter.constent.Const;
import com.example.gjjadapter.controller.ExampleQueryController;
import com.example.gjjadapter.controller.TransportRequest;
import com.example.gjjadapter.controller.TransportResponse;
import com.example.gjjadapter.filter.RequestFilter;
import com.example.gjjadapter.impl.ExampleQueryInteractImpl;
import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.manager.DownstreamClient;
import com.example.gjjadapter.manager.ExampleQueryManager;
import com.example.gjjadapter.manager.LocalSerialNoGenerator;
import com.example.gjjadapter.out.ExampleQueryResponse;
import com.example.gjjadapter.socket.SocketFrameCodec;
import com.example.gjjadapter.socket.TransactionCodeRouter;
import com.example.gjjadapter.socket.TransactionHandler;
import com.example.gjjadapter.utils.MessageCodec;
import com.example.gjjadapter.utils.MessageCodecRegistry;
import com.example.gjjadapter.utils.crypto.CipherResult;
import com.example.gjjadapter.utils.crypto.CryptoConfig;
import com.example.gjjadapter.utils.crypto.CryptoPrimitives;
import com.example.gjjadapter.utils.crypto.CryptoProvider;
import com.example.gjjadapter.utils.crypto.EnvelopeCryptoProvider;
import com.example.gjjadapter.utils.crypto.StaticSm4EcbCryptoProvider;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/** 无外部依赖的结构冒烟测试。 */
public final class SkeletonSmokeTest {
    private SkeletonSmokeTest() {
    }

    public static void main(String[] args) {
        String regionId = "EXAMPLE_REGION";
        RegionProfile profile = exampleProfile(regionId);
        InMemoryRegionProfileRegistry profiles = new InMemoryRegionProfileRegistry()
                .register(profile);

        ExampleQueryRequest dto = exampleRequest();
        FixedMessageCodec codec = new FixedMessageCodec(dto);
        MessageCodecRegistry codecs = new MessageCodecRegistry().register(codec);
        RecordingBackend backend = new RecordingBackend();
        CountingFilter filter = new CountingFilter();
        ReversibleCryptoPrimitives primitives = new ReversibleCryptoPrimitives();
        CryptoConfig cryptoConfig = new CryptoConfig(true, primitives);

        BusinessConstruct construct = new BusinessConstruct();
        ExampleQueryManager manager = construct.exampleQueryManager(
                profiles, backend, new LocalSerialNoGenerator());
        ExampleQueryInteractImpl interact = construct.exampleQueryInteract(manager);
        ExampleQueryController controller = construct.exampleQueryController(
                profiles, cryptoConfig, codecs, manager, interact,
                new FilterConfig().add(filter));

        CryptoProvider provider = cryptoConfig.resolve(profile, Const.TX_A);
        CipherResult encryptedRequest = provider.encrypt(FixedMessageCodec.REQUEST_TEXT);
        TransportRequest transportRequest = transportRequest(
                regionId, encryptedRequest.getSecret(), encryptedRequest.getMessage());
        TransportResponse encryptedResponse = controller.exampleQuery(transportRequest);

        assertEquals(FixedMessageCodec.RESPONSE_TEXT,
                provider.decrypt(encryptedResponse.getSecret(), encryptedResponse.getMessage()),
                "加密响应应可在边界解密");
        assertExampleResult(codec.lastResponse());
        assertEquals("TARGET_CATEGORY", backend.lastRequest().get("externalCategory"),
                "应应用配置化码值映射");
        assertEquals("2026-07-31", backend.lastRequest().get("externalDate"),
                "应应用配置化日期格式");
        assertTrue(backend.lastRequest().get("externalSerial") != null,
                "应生成下游流水号");
        assertEquals(Integer.valueOf(1), Integer.valueOf(filter.beforeCount),
                "过滤器 before 应执行一次");
        assertEquals(Integer.valueOf(1), Integer.valueOf(filter.afterCount),
                "过滤器 after 应执行一次");

        profile.setEncryptionEnabled(false);
        TransactionCodeRouter socketRouter = new TransactionCodeRouter()
                .register(Const.TX_A, new TransactionHandler() {
                    @Override
                    public TransportResponse handle(TransportRequest request) {
                        return controller.exampleQuery(request);
                    }
                });
        TransportResponse plainResponse = socketRouter.route(
                transportRequest(regionId, null, FixedMessageCodec.REQUEST_TEXT));
        assertEquals(FixedMessageCodec.RESPONSE_TEXT, plainResponse.getMessage(),
                "开关关闭时响应应明文直通");

        TransportResponse directResponse = controller.exampleQueryDirect(
                transportRequest(regionId, null, FixedMessageCodec.REQUEST_TEXT));
        assertEquals(FixedMessageCodec.RESPONSE_TEXT, directResponse.getMessage(),
                "controller-to-manager 旁路应可用");
        assertEquals(Integer.valueOf(3), Integer.valueOf(filter.beforeCount),
                "三次入口调用均应经过过滤器");
        assertEquals(Integer.valueOf(3), Integer.valueOf(filter.afterCount),
                "三次入口调用均应完成过滤器清理");

        SocketFrameCodec frameCodec = new SocketFrameCodec();
        assertFrameRoundTrip(frameCodec, "UTF-8");
        assertFrameRoundTrip(frameCodec, "GBK");
        assertEnvelopeRoundTrip(cryptoConfig);
        System.out.println("SkeletonSmokeTest PASSED");
    }

    private static RegionProfile exampleProfile(String regionId) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId(regionId);
        profile.setEncryptionEnabled(true);
        profile.setStaticSm4Key(UUID.randomUUID().toString());
        profile.setMessageFormat(FixedMessageCodec.FORMAT);
        profile.setCharset("UTF-8");
        profile.putCryptoScheme(Const.TX_A, StaticSm4EcbCryptoProvider.SCHEME);

        Map<String, String> requestMappings = new LinkedHashMap<>();
        requestMappings.put("referenceNo", "externalReference");
        requestMappings.put("categoryCode", "externalCategory");
        profile.putFieldMappings(Const.MAPPING_EXAMPLE_REQUEST, requestMappings);

        Map<String, String> responseMappings = new LinkedHashMap<>();
        responseMappings.put("remoteValue", "resultValue");
        profile.putFieldMappings(Const.MAPPING_EXAMPLE_RESPONSE, responseMappings);
        profile.putCodeMapping(Const.DIMENSION_CATEGORY,
                "SOURCE_CATEGORY", "TARGET_CATEGORY");
        profile.putConfiguredValue(Const.CONFIG_CATEGORY_TARGET_FIELD, "externalCategory");
        profile.putConfiguredValue(Const.CONFIG_SERIAL_TARGET_FIELD, "externalSerial");
        profile.putConfiguredValue(Const.CONFIG_DATE_TARGET_FIELD, "externalDate");
        profile.putConfiguredValue(Const.CONFIG_DATE_SOURCE_PATTERN, "yyyyMMdd");
        profile.putConfiguredValue(Const.CONFIG_DATE_TARGET_PATTERN, "yyyy-MM-dd");
        return profile;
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
            String regionId, String secret, String body) {
        TransportRequest request = new TransportRequest();
        request.setRegionId(regionId);
        request.setTransactionCode(Const.TX_A);
        request.setSecret(secret);
        request.setBody(body);
        return request;
    }

    private static void assertExampleResult(ExampleQueryResponse response) {
        assertEquals("RESULT_VALUE", response.getResultValue(),
                "响应字段映射应生效");
        assertEquals("SUCCESS", response.getResponseCode(),
                "统一成功码应生效");
        assertEquals("REQUEST_SERIAL", response.getRequestSerialNo(),
                "请求流水应回传");
    }

    private static void assertFrameRoundTrip(SocketFrameCodec codec, String charset) {
        String message = "FRAME_TEXT";
        assertEquals(message, codec.decode(codec.encode(message, charset), charset),
                charset + " 帧编解码应往返一致");
    }

    private static void assertEnvelopeRoundTrip(CryptoConfig cryptoConfig) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId("ENVELOPE_REGION");
        profile.setEncryptionEnabled(true);
        profile.setPeerPublicKey(UUID.randomUUID().toString());
        profile.setSelfPrivateKey(UUID.randomUUID().toString());
        profile.putCryptoScheme(Const.TX_A, EnvelopeCryptoProvider.SCHEME);
        CryptoProvider provider = cryptoConfig.resolve(profile, Const.TX_A);
        CipherResult first = provider.encrypt("ENVELOPE_TEXT");
        CipherResult second = provider.encrypt("ENVELOPE_TEXT");
        assertEquals("ENVELOPE_TEXT", provider.decrypt(first.getSecret(), first.getMessage()),
                "数字信封方案应可往返");
        assertTrue(!first.getSecret().equals(second.getSecret()),
                "每个数字信封报文应生成新的会话密钥");
    }

    private static void assertEquals(Object expected, Object actual, String message) {
        if (expected == null ? actual != null : !expected.equals(actual)) {
            throw new AssertionError(message + ": expected=" + expected + ", actual=" + actual);
        }
    }

    private static void assertTrue(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    private static final class FixedMessageCodec implements MessageCodec {
        private static final String FORMAT = "TEST";
        private static final String REQUEST_TEXT = "REQUEST_TEXT";
        private static final String RESPONSE_TEXT = "RESPONSE_TEXT";

        private final ExampleQueryRequest request;
        private Object lastEncoded;

        private FixedMessageCodec(ExampleQueryRequest request) {
            this.request = request;
        }

        @Override
        public <T> T decode(String text, Class<T> type) {
            assertEquals(REQUEST_TEXT, text, "Codec 应收到边界解密后的明文");
            if (!type.isInstance(request)) {
                throw new IllegalArgumentException("测试 Codec 不支持类型 " + type.getName());
            }
            return type.cast(request);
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
            if (!(lastEncoded instanceof ExampleQueryResponse)) {
                throw new AssertionError("Codec 未收到 ExampleQueryResponse");
            }
            return (ExampleQueryResponse) lastEncoded;
        }
    }

    private static final class RecordingBackend implements DownstreamClient {
        private Map<String, Object> lastRequest;

        @Override
        public Map<String, Object> exchange(
                String address, String transactionCode, Map<String, Object> request) {
            lastRequest = new LinkedHashMap<>(request);
            Map<String, Object> response = new LinkedHashMap<>();
            response.put("remoteValue", "RESULT_VALUE");
            return response;
        }

        private Map<String, Object> lastRequest() {
            return lastRequest;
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
            return UUID.randomUUID().toString();
        }

        private String reverse(String value) {
            return new StringBuilder(value).reverse().toString();
        }
    }
}
