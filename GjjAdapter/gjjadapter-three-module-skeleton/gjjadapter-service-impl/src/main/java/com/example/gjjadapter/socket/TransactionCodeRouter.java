package com.example.gjjadapter.socket;

import com.example.gjjadapter.controller.TransportRequest;
import com.example.gjjadapter.controller.TransportResponse;
import com.example.gjjadapter.excep.BusinessException;
import com.example.gjjadapter.excep.ErrorCode;
import java.util.LinkedHashMap;
import java.util.Map;

/** Socket 常用的交易码分发表，与方法级路由互为可插拔方案。 */
public class TransactionCodeRouter {
    private final Map<String, TransactionHandler> handlers = new LinkedHashMap<>();

    public TransactionCodeRouter register(String transactionCode, TransactionHandler handler) {
        if (transactionCode == null || handler == null) {
            throw new IllegalArgumentException("交易码和处理器不能为空");
        }
        handlers.put(transactionCode, handler);
        return this;
    }

    public TransportResponse route(TransportRequest request) {
        if (request == null) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST);
        }
        TransactionHandler handler = handlers.get(request.getTransactionCode());
        if (handler == null) {
            throw new BusinessException(ErrorCode.ROUTE_NOT_FOUND);
        }
        return handler.handle(request);
    }
}
