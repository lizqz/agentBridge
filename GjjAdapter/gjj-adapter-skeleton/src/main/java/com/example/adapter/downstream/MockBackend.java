package com.example.adapter.downstream;

import java.util.Collections;
import java.util.function.Function;

/** 下游桩:本地测试用,返回固定/可配样例数据,替代真实 ESB/平台/中心。 */
public class MockBackend implements DownstreamClient {
    private final Function<Object, Object> responder;

    public MockBackend() { this(request -> Collections.emptyMap()); }

    public MockBackend(Function<Object, Object> responder) {
        this.responder = responder;
    }

    @Override public Object call(Object req) { return responder.apply(req); }
    @Override public String name() { return "mock-backend"; }
}
