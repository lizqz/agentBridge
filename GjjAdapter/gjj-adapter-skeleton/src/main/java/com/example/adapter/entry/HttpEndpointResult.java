package com.example.adapter.entry;

/** 中性 HTTP 端点结果；secret 仅为协议扩展预留。 */
public class HttpEndpointResult {
    private final String body;
    private final String secret;

    public HttpEndpointResult(String body, String secret) {
        this.body = body;
        this.secret = secret;
    }

    public String getBody() {
        return body;
    }

    public String getSecret() {
        return secret;
    }
}
