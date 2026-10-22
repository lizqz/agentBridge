package com.example.gjjadapter.controller;

/** HTTP/Socket 共用的中性边界响应信封。 */
public class TransportResponse {
    private String secret;
    private String message;

    public TransportResponse() {
    }

    public TransportResponse(String secret, String message) {
        this.secret = secret;
        this.message = message;
    }

    public String getSecret() { return secret; }
    public void setSecret(String secret) { this.secret = secret; }
    public String getMessage() { return message; }
    public void setMessage(String message) { this.message = message; }
}
