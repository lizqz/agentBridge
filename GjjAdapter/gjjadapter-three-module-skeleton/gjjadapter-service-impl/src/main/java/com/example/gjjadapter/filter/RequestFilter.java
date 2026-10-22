package com.example.gjjadapter.filter;

import com.example.gjjadapter.controller.TransportRequest;
import com.example.gjjadapter.controller.TransportResponse;

/** 边界请求过滤器抽象，供鉴权、限流和追踪组件接入。 */
public interface RequestFilter {
    void before(TransportRequest request);
    void after(TransportRequest request, TransportResponse response);
}
