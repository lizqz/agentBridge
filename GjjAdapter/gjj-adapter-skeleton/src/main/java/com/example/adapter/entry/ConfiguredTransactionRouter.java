package com.example.adapter.entry;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.Function;

/** Java 8 方法级交易路由表。 */
public class ConfiguredTransactionRouter implements TransactionRouter {
    private final Map<String, Function<Object, Object>> handlers = new LinkedHashMap<>();

    public <REQ, RESP> ConfiguredTransactionRouter register(
            String txCode, Class<REQ> requestType, Function<REQ, RESP> handler) {
        handlers.put(txCode, request -> {
            if (!requestType.isInstance(request)) {
                throw new IllegalArgumentException(
                        "交易 " + txCode + " 请求类型应为 " + requestType.getName());
            }
            return handler.apply(requestType.cast(request));
        });
        return this;
    }

    @Override
    public Object route(String txCode, Object request) {
        Function<Object, Object> handler = handlers.get(txCode);
        if (handler == null) {
            throw new IllegalArgumentException("未注册交易: " + txCode);
        }
        return handler.apply(request);
    }
}
