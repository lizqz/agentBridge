package com.example.gjjadapter.ws.cxf.interceptor;

/** CXF 客户端拦截器占位；接入 CXF 后改为对应拦截器基类。 */
public class SoapClientInterceptor {
    public String beforeSend(String message) {
        return message;
    }
}
