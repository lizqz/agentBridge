package com.example.adapter.orchestration;

/** 一笔交互的上下文:原始请求 DTO、响应 DTO、流水号、交易标识等,贯穿模板各步。 */
public class InteractContext {
    private Object request;
    private Object response;
    private String serialNo;
    private String txCode;
    public Object getRequest() { return request; }
    public void setRequest(Object request) { this.request = request; }
    public Object getResponse() { return response; }
    public void setResponse(Object response) { this.response = response; }
    public String getSerialNo() { return serialNo; }
    public void setSerialNo(String serialNo) { this.serialNo = serialNo; }
    public String getTxCode() { return txCode; }
    public void setTxCode(String txCode) { this.txCode = txCode; }
}
