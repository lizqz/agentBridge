package com.example.gjjadapter.in;

import com.example.gjjadapter.in.base.BaseRequest;

/** 通用操作请求契约。 */
public class OperateRequest extends BaseRequest {
    private static final long serialVersionUID = 1L;

    private String operationType;
    private String payload;

    public String getOperationType() { return operationType; }
    public void setOperationType(String operationType) { this.operationType = operationType; }
    public String getPayload() { return payload; }
    public void setPayload(String payload) { this.payload = payload; }
}
