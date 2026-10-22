package com.example.gjjadapter.manager;

import com.example.gjjadapter.in.ExampleQueryRequest;
import java.util.LinkedHashMap;
import java.util.Map;

/** ExampleQuery 在 manager 内部传递的中性上下文。 */
public class ExampleQueryContext {
    private final ExampleQueryRequest request;
    private final String businessSerialNo;
    private Map<String, Object> downstreamRequest = new LinkedHashMap<>();
    private Map<String, Object> downstreamResponse = new LinkedHashMap<>();

    public ExampleQueryContext(ExampleQueryRequest request, String businessSerialNo) {
        this.request = request;
        this.businessSerialNo = businessSerialNo;
    }

    public ExampleQueryRequest getRequest() { return request; }
    public String getBusinessSerialNo() { return businessSerialNo; }
    public Map<String, Object> getDownstreamRequest() { return downstreamRequest; }
    public void setDownstreamRequest(Map<String, Object> downstreamRequest) {
        this.downstreamRequest = downstreamRequest;
    }
    public Map<String, Object> getDownstreamResponse() { return downstreamResponse; }
    public void setDownstreamResponse(Map<String, Object> downstreamResponse) {
        this.downstreamResponse = downstreamResponse;
    }
}
