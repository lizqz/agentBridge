package com.example.adapter.example;

/** 示例交易上下文:贯穿 manager 四段。 */
public class ExampleTxContext {
    private ExampleTxRequest request;
    private String serialNo;
    private Object downstreamData;
    private ExampleTxResponse response;
    public ExampleTxRequest getRequest() { return request; }
    public void setRequest(ExampleTxRequest request) { this.request = request; }
    public String getSerialNo() { return serialNo; }
    public void setSerialNo(String serialNo) { this.serialNo = serialNo; }
    public Object getDownstreamData() { return downstreamData; }
    public void setDownstreamData(Object d) { this.downstreamData = d; }
    public ExampleTxResponse getResponse() { return response; }
    public void setResponse(ExampleTxResponse r) { this.response = r; }
}
