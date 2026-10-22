package com.example.adapter;

import com.example.adapter.adaptation.ConfiguredCodeMappingAdapter;
import com.example.adapter.adaptation.MessageCodec;
import com.example.adapter.adaptation.SimpleJsonMessageCodec;
import com.example.adapter.config.RegionProfile;
import com.example.adapter.config.ZjszAdapterConfiguration;
import com.example.adapter.config.ZjszRegionProfileFactory;
import com.example.adapter.crypto.CipherResult;
import com.example.adapter.crypto.CryptoConfig;
import com.example.adapter.crypto.CryptoPrimitives;
import com.example.adapter.crypto.EnvelopeCryptoProvider;
import com.example.adapter.entry.HttpEndpointResult;
import com.example.adapter.entry.ZjszGatewayController;
import com.example.adapter.zjsz001.Zjsz001Request;
import java.math.BigDecimal;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** 无测试框架依赖的四交易冒烟测试。 */
@SuppressWarnings("unchecked")
public final class ZjszAdapterSmokeTest {
    private final MessageCodec codec = new SimpleJsonMessageCodec();

    public static void main(String[] args) {
        new ZjszAdapterSmokeTest().run();
        System.out.println("ZJSZ adapter smoke tests: PASS");
    }

    private void run() {
        testProfileAndCodec();
        testFourPlainRoutes();
        testEnvelopeRouteAndProvider();
        testMissingKeyRejected();
    }

    private void testProfileAndCodec() {
        Map<String, String> endpoints = new LinkedHashMap<>();
        endpoints.put("ZJSZ001", "/configured-by-deployer");
        RegionProfile profile = profile(false, null, null, endpoints);
        check(profile.codeTable("certificateType").size() == 19, "证件码表应有 19 条");
        check(profile.codeTable("bank").size() == 31, "银行码表应有 31 条");
        check(profile.codeTable("fundCenter").size() == 80, "中心码表应有 80 条");
        check(profile.codeTable("administrativeDivision").size() == 17, "行政区划应有 17 条");
        check("C33011".equals(profile.codeTable("centerNode").get("330101000000000")),
                "中心节点映射不正确");
        check("/configured-by-deployer".equals(profile.endpointPath("ZJSZ001")),
                "HTTP 路径应由部署配置注入");
        for (String txCode : new String[]{"ZJSZ001", "ZJSZ002", "ZJSZ003", "ZJSZ004"}) {
            check("ENVELOPE_SM2_SM4".equals(profile.cryptoScheme(txCode)),
                    txCode + " 加密方案不正确");
        }
        check(profile.nextSerialNo().length() == 20, "发送流水号必须为 20 位");

        boolean rejected = false;
        try {
            new ConfiguredCodeMappingAdapter(profile).map("certificateType", "not-defined");
        } catch (IllegalArgumentException expected) {
            rejected = true;
        }
        check(rejected, "未知码值必须拒绝");

        Zjsz001Request request = codec.decode(
                "{\"XingMing\":\"测试姓名\",\"FWZJ\":12.34}", Zjsz001Request.class);
        check("测试姓名".equals(request.getXingMing()), "DTO 字段大小写应保持原文");
        check(new BigDecimal("12.34").equals(request.getFWZJ()), "金额应反序列化为 BigDecimal");
    }

    private void testFourPlainRoutes() {
        RegionProfile profile = profile(false, null, null, Collections.<String, String>emptyMap());
        Map<String, Object> mockResponses = mockResponses();
        ZjszGatewayController controller = ZjszAdapterConfiguration.create(
                profile, null, mockResponses);

        HttpEndpointResult result001 = controller.zjsz001(outer("ZJSZ001", data001(), false));
        Map<String, Object> outer001 = codec.decode(result001.getBody(), Map.class);
        check("0000".equals(outer001.get("JYJG")), "ZJSZ001 应返回 Mock 成功码");
        check(!outer001.containsKey("KCHJE"), "KCHJE 只能位于 DATA 内");
        Map<String, Object> data001 = codec.decode((String) outer001.get("DATA"), Map.class);
        check(new BigDecimal("123.45").equals(data001.get("KCHJE")), "ZJSZ001 DATA 金额不正确");

        assertSuccess(controller.zjsz002(outer("ZJSZ002", data002(), false)), "ZJSZ002");
        assertSuccess(controller.zjsz003(outer("ZJSZ003", data003(), false)), "ZJSZ003");
        assertSuccess(controller.zjsz004(outer("ZJSZ004", data004(), false)), "ZJSZ004");
    }

    private void testEnvelopeRouteAndProvider() {
        FakeCryptoPrimitives primitives = new FakeCryptoPrimitives();
        RegionProfile profile = profile(
                true, "configured-peer-public-key", "configured-self-private-key",
                Collections.<String, String>emptyMap());
        ZjszGatewayController controller = ZjszAdapterConfiguration.create(
                profile, primitives, mockResponses());

        HttpEndpointResult result = controller.zjsz001(outer("ZJSZ001", data001(), true));
        Map<String, Object> response = codec.decode(result.getBody(), Map.class);
        String encryptedData = String.valueOf(response.get("DATA"));
        check(encryptedData.startsWith("ENC:"), "加密开关开启时响应 DATA 必须加密");
        check(result.getSecret() == null, "ZJSZ001 响应协议没有新的 LSMY");
        Map<String, Object> responseData = codec.decode(
                encryptedData.substring("ENC:".length()), Map.class);
        check(new BigDecimal("123.45").equals(responseData.get("KCHJE")),
                "加密响应 DATA 内容不正确");
        assertSuccess(controller.zjsz002(outer("ZJSZ002", data002(), true)), "ZJSZ002");
        assertSuccess(controller.zjsz003(outer("ZJSZ003", data003(), true)), "ZJSZ003");
        assertSuccess(controller.zjsz004(outer("ZJSZ004", data004(), true)), "ZJSZ004");
        check(primitives.decryptCalls == 5,
                "四笔请求解密及 ZJSZ001 响应密钥复用的调用次数不正确");

        EnvelopeCryptoProvider provider = new EnvelopeCryptoProvider(
                primitives, "configured-peer-public-key", "configured-self-private-key");
        check("plain".equals(provider.decrypt("request-secret", "ENC:plain")),
                "Envelope decrypt 编排不正确");
        CipherResult outbound = provider.encrypt("reply");
        check(outbound.getSecret().startsWith("SM2:"), "新信封应包含 SM2 会话密钥");
        check("ENC:reply".equals(outbound.getMessage()), "新信封 SM4 密文不正确");
    }

    private void testMissingKeyRejected() {
        RegionProfile profile = profile(
                true, null, null, Collections.<String, String>emptyMap());
        boolean rejected = false;
        try {
            new CryptoConfig(true, new FakeCryptoPrimitives()).resolve(profile, "ZJSZ001");
        } catch (IllegalStateException expected) {
            rejected = true;
        }
        check(rejected, "加密开启时缺少配置密钥必须失败");
    }

    private RegionProfile profile(
            boolean encryption,
            String peerPublicKey,
            String selfPrivateKey,
            Map<String, String> endpoints) {
        return ZjszRegionProfileFactory.create(
                "test-region",
                encryption,
                peerPublicKey,
                selfPrivateKey,
                "C33011",
                "mock://configured-downstream",
                endpoints);
    }

    private Map<String, Object> mockResponses() {
        Map<String, Object> responses = new LinkedHashMap<>();
        Map<String, Object> query = successResponse();
        query.put("KCHJE", new BigDecimal("123.45"));
        responses.put("ZJSZ001", query);
        responses.put("ZJSZ002", successResponse());
        responses.put("ZJSZ003", successResponse());
        responses.put("ZJSZ004", successResponse());
        return responses;
    }

    private Map<String, Object> successResponse() {
        Map<String, Object> response = new LinkedHashMap<>();
        response.put("JYJG", "0000");
        response.put("JGMS", "mock-ok");
        return response;
    }

    private String outer(String txCode, Map<String, Object> data, boolean encrypted) {
        Map<String, Object> outer = new LinkedHashMap<>();
        outer.put("ZXBH", "330101000000000");
        outer.put("YHBH", "313041");
        outer.put("FSLSH", "33011260731000000001");
        outer.put("FSRQ", "20260731");
        outer.put("FSSJ", "120000");
        outer.put("JYDM", txCode);
        outer.put("LSMY", "request-secret");
        String plainData = codec.encode(data);
        outer.put("DATA", encrypted ? "ENC:" + plainData : data);
        return codec.encode(outer);
    }

    private Map<String, Object> data001() {
        Map<String, Object> data = baseData();
        data.put("JKRZJLX", "01");
        data.put("YZJKRGX", "01");
        data.put("FWZJ", new BigDecimal("1000000.00"));
        data.put("JKFFE", new BigDecimal("800000.00"));
        data.put("JKFFR", "20200101");
        data.put("DKYE", new BigDecimal("500000.00"));
        data.put("DKZT", "01");
        data.put("DKD", "330100");
        data.put("DKLX", "01");
        return data;
    }

    private Map<String, Object> data002() {
        Map<String, Object> data = data001();
        data.put("YWSQBH", "023301012026073100000001");
        data.put("CHZE", new BigDecimal("1000.00"));
        data.put("CHBJ", new BigDecimal("900.00"));
        data.put("CHLX", new BigDecimal("100.00"));
        data.put("HKLX", "01");
        data.put("SLQD", "01");
        return data;
    }

    private Map<String, Object> data003() {
        Map<String, Object> data = baseData();
        data.put("YWSQBH", "023301012026073100000001");
        data.put("CHZE", new BigDecimal("1000.00"));
        data.put("YWSHJG", "0");
        data.put("ZJZZZT", "0");
        data.put("ZJZZRQ", "20260731");
        return data;
    }

    private Map<String, Object> data004() {
        Map<String, Object> data = baseData();
        data.put("YWSQBH", "023301012026073100000001");
        data.put("CHZE", new BigDecimal("1000.00"));
        data.put("CHJG", "0");
        return data;
    }

    private Map<String, Object> baseData() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("XingMing", "测试姓名");
        data.put("ZJLX", "01");
        data.put("ZJHM", "330000000000000000");
        data.put("SYDKWYBH", "mock-loan-reference");
        return data;
    }

    private void assertSuccess(HttpEndpointResult result, String txCode) {
        Map<String, Object> response = codec.decode(result.getBody(), Map.class);
        check("0000".equals(response.get("JYJG")), txCode + " 应返回 Mock 成功码");
        check(txCode.equals(response.get("JYDM")), txCode + " 响应交易码不正确");
    }

    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    private static final class FakeCryptoPrimitives implements CryptoPrimitives {
        private int decryptCalls;

        @Override
        public String sm2Encrypt(String text, String publicKey) {
            return "SM2:" + text;
        }

        @Override
        public String sm2Decrypt(String cipher, String privateKey) {
            decryptCalls++;
            return "session-key";
        }

        @Override
        public String sm4Encrypt(String text, String key) {
            return "ENC:" + text;
        }

        @Override
        public String sm4Decrypt(String cipher, String key) {
            if (!cipher.startsWith("ENC:")) {
                throw new IllegalArgumentException("测试密文格式不正确");
            }
            return cipher.substring("ENC:".length());
        }

        @Override
        public String generateSessionKey(int len) {
            return "generated-session-key";
        }
    }
}
