package com.example.adapter.entry;

import com.example.adapter.adaptation.ConfiguredFieldMappingAdapter;
import com.example.adapter.adaptation.FieldMappingAdapter;
import com.example.adapter.adaptation.MessageCodec;
import com.example.adapter.config.RegionProfile;
import com.example.adapter.crypto.CipherResult;
import com.example.adapter.crypto.CryptoConfig;
import com.example.adapter.crypto.CryptoProvider;
import com.example.adapter.crypto.EnvelopeCryptoProvider;
import com.example.adapter.zjsz.AbstractZjszRequest;
import com.example.adapter.zjsz.AbstractZjszResponse;
import com.example.adapter.zjsz001.Zjsz001Request;
import com.example.adapter.zjsz001.Zjsz001Response;
import com.example.adapter.zjsz002.Zjsz002Request;
import com.example.adapter.zjsz002.Zjsz002Response;
import com.example.adapter.zjsz003.Zjsz003Request;
import com.example.adapter.zjsz003.Zjsz003Response;
import com.example.adapter.zjsz004.Zjsz004Request;
import com.example.adapter.zjsz004.Zjsz004Response;
import java.util.LinkedHashMap;
import java.util.Map;

/** 文档四笔 JSON 交易的 HTTP 方法级入口。 */
@SuppressWarnings("unchecked")
public class ZjszGatewayController {
    private final RegionProfile profile;
    private final CryptoConfig cryptoConfig;
    private final MessageCodec codec;
    private final TransactionRouter router;

    public ZjszGatewayController(
            RegionProfile profile,
            CryptoConfig cryptoConfig,
            MessageCodec codec,
            TransactionRouter router) {
        this.profile = profile;
        this.cryptoConfig = cryptoConfig;
        this.codec = codec;
        this.router = router;
    }

    public HttpEndpointResult zjsz001(String body) {
        return handle("ZJSZ001", body, Zjsz001Request.class, Zjsz001Response.class);
    }

    public HttpEndpointResult zjsz002(String body) {
        return handle("ZJSZ002", body, Zjsz002Request.class, Zjsz002Response.class);
    }

    public HttpEndpointResult zjsz003(String body) {
        return handle("ZJSZ003", body, Zjsz003Request.class, Zjsz003Response.class);
    }

    public HttpEndpointResult zjsz004(String body) {
        return handle("ZJSZ004", body, Zjsz004Request.class, Zjsz004Response.class);
    }

    public String endpointPath(String txCode) {
        return profile.endpointPath(txCode);
    }

    private <REQ extends AbstractZjszRequest, RESP extends AbstractZjszResponse>
            HttpEndpointResult handle(
                    String txCode, String body, Class<REQ> requestType, Class<RESP> responseType) {
        Map<String, Object> outer = codec.decode(body, Map.class);
        REQ request = instantiate(requestType);
        fieldMapping(txCode + ".request.outer").map(outer, request);
        Object dataValue = outer.get("DATA");
        if (dataValue == null) {
            throw new IllegalArgumentException("交易 " + txCode + " 缺少 DATA");
        }
        String transmittedData = dataValue instanceof String
                ? (String) dataValue : codec.encode(dataValue);
        request.setDATA(transmittedData);
        if (!txCode.equals(request.getJYDM())) {
            throw new IllegalArgumentException(
                    "入口交易 " + txCode + " 与报文 JYDM " + request.getJYDM() + " 不一致");
        }

        CryptoProvider provider = null;
        String plainData = transmittedData;
        if (cryptoConfig.isEncryptOn()) {
            provider = cryptoConfig.resolve(profile, txCode);
            plainData = provider.decrypt(request.getLSMY(), transmittedData);
        }
        Map<String, Object> data = codec.decode(plainData, Map.class);
        fieldMapping(txCode + ".request.data").map(data, request);

        Object routed = router.route(txCode, request);
        if (!responseType.isInstance(routed)) {
            throw new IllegalStateException("交易 " + txCode + " 返回类型不正确");
        }
        RESP response = responseType.cast(routed);
        Map<String, Object> responseOuter = new LinkedHashMap<>();
        fieldMapping(txCode + ".response.outer").map(response, responseOuter);

        Map<String, String> responseDataMappings = profile.fieldMappings(
                txCode + ".response.data");
        String responseSecret = null;
        if (!responseDataMappings.isEmpty()) {
            Map<String, Object> responseData = new LinkedHashMap<>();
            new ConfiguredFieldMappingAdapter(responseDataMappings).map(response, responseData);
            String responsePlain = codec.encode(responseData);
            String responseMessage = responsePlain;
            if (cryptoConfig.isEncryptOn()) {
                if (!(provider instanceof EnvelopeCryptoProvider)) {
                    throw new IllegalStateException(
                            "交易 " + txCode + " 的 DATA 响应要求数字信封 Provider");
                }
                CipherResult encrypted = ((EnvelopeCryptoProvider) provider)
                        .encryptWithRequestSecret(request.getLSMY(), responsePlain);
                responseSecret = encrypted.getSecret();
                responseMessage = encrypted.getMessage();
            }
            responseOuter.put("DATA", responseMessage);
        }
        return new HttpEndpointResult(codec.encode(responseOuter), responseSecret);
    }

    private FieldMappingAdapter fieldMapping(String name) {
        return new ConfiguredFieldMappingAdapter(profile.fieldMappings(name));
    }

    private <T> T instantiate(Class<T> type) {
        try {
            return type.getDeclaredConstructor().newInstance();
        } catch (ReflectiveOperationException error) {
            throw new IllegalArgumentException("无法创建请求 DTO " + type.getName(), error);
        }
    }
}
