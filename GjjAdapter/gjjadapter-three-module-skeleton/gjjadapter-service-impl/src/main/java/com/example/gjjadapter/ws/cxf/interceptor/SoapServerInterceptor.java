package com.example.gjjadapter.ws.cxf.interceptor;

/** CXF 服务端拦截器占位；接入 CXF 后改为对应拦截器基类。 */
public class SoapServerInterceptor {
    public String afterReceive(String message) {
        return message;
    }
}
