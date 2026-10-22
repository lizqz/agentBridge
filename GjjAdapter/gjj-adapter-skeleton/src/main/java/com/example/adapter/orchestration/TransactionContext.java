package com.example.adapter.orchestration;

/** 四段 manager 共用的中性交易上下文。 */
public class TransactionContext<REQ, RESP> {
    private REQ request;
    private String serialNo;
    private String downstreamRequest;
    private Object downstreamData;
    private RESP response;

    public REQ getRequest() { return request; }
    public void setRequest(REQ request) { this.request = request; }
    public String getSerialNo() { return serialNo; }
    public void setSerialNo(String serialNo) { this.serialNo = serialNo; }
    public String getDownstreamRequest() { return downstreamRequest; }
    public void setDownstreamRequest(String downstreamRequest) { this.downstreamRequest = downstreamRequest; }
    public Object getDownstreamData() { return downstreamData; }
    public void setDownstreamData(Object downstreamData) { this.downstreamData = downstreamData; }
    public RESP getResponse() { return response; }
    public void setResponse(RESP response) { this.response = response; }
}
