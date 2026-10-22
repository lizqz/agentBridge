package com.example.gjjadapter.controller;

/** HTTP/Socket 共用的中性边界请求信封。 */
public class TransportRequest {
    private String regionId;
    private String transactionCode;
    private String secret;
    private String body;

    public String getRegionId() { return regionId; }
    public void setRegionId(String regionId) { this.regionId = regionId; }
    public String getTransactionCode() { return transactionCode; }
    public void setTransactionCode(String transactionCode) {
        this.transactionCode = transactionCode;
    }
    public String getSecret() { return secret; }
    public void setSecret(String secret) { this.secret = secret; }
    public String getBody() { return body; }
    public void setBody(String body) { this.body = body; }
}
