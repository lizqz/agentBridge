package com.example.gjjadapter.controller;

import com.example.gjjadapter.api.InteractApi;
import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.out.ExampleQueryResponse;

/** 方法级路由：由接口方法直接确定交易，不维护交易码分发表。 */
public class MethodLevelRouter {
    private final InteractApi interactApi;

    public MethodLevelRouter(InteractApi interactApi) {
        this.interactApi = interactApi;
    }

    public ExampleQueryResponse exampleQuery(ExampleQueryRequest request) {
        return interactApi.exampleQuery(request);
    }
}
