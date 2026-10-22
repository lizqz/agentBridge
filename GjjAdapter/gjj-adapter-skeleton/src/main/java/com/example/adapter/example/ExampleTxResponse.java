package com.example.adapter.example;

/** 示例交易响应 DTO(对标 out-DTO)。 */
public class ExampleTxResponse {
    private String rtnCode;
    private String rtnMessage;
    public String getRtnCode() { return rtnCode; }
    public void setRtnCode(String rtnCode) { this.rtnCode = rtnCode; }
    public String getRtnMessage() { return rtnMessage; }
    public void setRtnMessage(String rtnMessage) { this.rtnMessage = rtnMessage; }
}
