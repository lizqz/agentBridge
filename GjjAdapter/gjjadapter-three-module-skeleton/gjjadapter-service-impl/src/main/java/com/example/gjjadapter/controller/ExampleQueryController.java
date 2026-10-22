package com.example.gjjadapter.controller;

import com.example.gjjadapter.config.FilterConfig;
import com.example.gjjadapter.config.RegionProfile;
import com.example.gjjadapter.config.RegionProfileRegistry;
import com.example.gjjadapter.excep.BusinessException;
import com.example.gjjadapter.excep.ErrorCode;
import com.example.gjjadapter.filter.RequestFilter;
import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.manager.ExampleQueryManager;
import com.example.gjjadapter.out.ExampleQueryResponse;
import com.example.gjjadapter.utils.CommonUtil;
import com.example.gjjadapter.utils.MessageCodec;
import com.example.gjjadapter.utils.MessageCodecRegistry;
import com.example.gjjadapter.utils.crypto.CipherResult;
import com.example.gjjadapter.utils.crypto.CryptoConfig;
import com.example.gjjadapter.utils.crypto.CryptoProvider;

/**
 * ExampleQuery HTTP 入口。加解密只发生在边界层，内部始终传递明文 DTO。
 */
public class ExampleQueryController {
    private final RegionProfileRegistry profileRegistry;
    private final CryptoConfig cryptoConfig;
    private final MessageCodecRegistry codecRegistry;
    private final MethodLevelRouter methodRouter;
    private final ExampleQueryManager manager;
    private final FilterConfig filterConfig;

    public ExampleQueryController(
            RegionProfileRegistry profileRegistry,
            CryptoConfig cryptoConfig,
            MessageCodecRegistry codecRegistry,
            MethodLevelRouter methodRouter,
            ExampleQueryManager manager,
            FilterConfig filterConfig) {
        this.profileRegistry = profileRegistry;
        this.cryptoConfig = cryptoConfig;
        this.codecRegistry = codecRegistry;
        this.methodRouter = methodRouter;
        this.manager = manager;
        this.filterConfig = filterConfig;
    }

    /** 一交易一端点，经方法级路由进入 Interact 薄壳。 */
    public TransportResponse exampleQuery(TransportRequest request) {
        return execute(request, new QueryHandler() {
            @Override
            public ExampleQueryResponse handle(ExampleQueryRequest value) {
                return methodRouter.exampleQuery(value);
            }
        });
    }

    /** 明确的 controller-to-manager 旁路，用于不需要 Interact 包装的接入方式。 */
    public TransportResponse exampleQueryDirect(TransportRequest request) {
        return execute(request, new QueryHandler() {
            @Override
            public ExampleQueryResponse handle(ExampleQueryRequest value) {
                return manager.process(value);
            }
        });
    }

    private TransportResponse execute(TransportRequest request, QueryHandler handler) {
        for (RequestFilter filter : filterConfig.filters()) {
            filter.before(request);
        }
        TransportResponse response = processBoundary(request, handler);
        for (RequestFilter filter : filterConfig.filters()) {
            filter.after(request, response);
        }
        return response;
    }

    private TransportResponse processBoundary(TransportRequest request, QueryHandler handler) {
        validateEnvelope(request);
        RegionProfile profile = profileRegistry.load(request.getRegionId());
        MessageCodec codec = codecRegistry.resolve(profile.getMessageFormat());
        CryptoProvider provider = null;
        String plainBody = request.getBody();
        if (cryptoConfig.isEncryptOn(profile)) {
            provider = cryptoConfig.resolve(profile, request.getTransactionCode());
            plainBody = provider.decrypt(request.getSecret(), request.getBody());
        }

        ExampleQueryRequest dto = codec.decode(plainBody, ExampleQueryRequest.class);
        if (dto == null) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST, "请求报文无法解析");
        }
        dto.setRegionId(request.getRegionId());
        dto.setTransactionCode(request.getTransactionCode());
        ExampleQueryResponse result = handler.handle(dto);
        String responseText = codec.encode(result);

        if (provider == null) {
            return new TransportResponse(null, responseText);
        }
        CipherResult cipherResult = provider.encrypt(responseText);
        return new TransportResponse(cipherResult.getSecret(), cipherResult.getMessage());
    }

    private void validateEnvelope(TransportRequest request) {
        if (request == null
                || CommonUtil.isBlank(request.getRegionId())
                || CommonUtil.isBlank(request.getTransactionCode())
                || request.getBody() == null) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST);
        }
    }

    private interface QueryHandler {
        ExampleQueryResponse handle(ExampleQueryRequest request);
    }
}
