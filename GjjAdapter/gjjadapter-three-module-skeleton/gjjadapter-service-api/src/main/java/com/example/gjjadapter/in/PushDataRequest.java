package com.example.gjjadapter.in;

import com.example.gjjadapter.in.base.BaseRequest;

/** 通用推送请求契约。 */
public class PushDataRequest extends BaseRequest {
    private static final long serialVersionUID = 1L;

    private String payload;

    public String getPayload() { return payload; }
    public void setPayload(String payload) { this.payload = payload; }
}
