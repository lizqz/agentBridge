package com.example.gjjadapter.out.base;

import java.io.Serializable;

/** 公共响应头；错误码和值由具体地区配置确定。 */
public class BaseResponse implements Serializable {
    private static final long serialVersionUID = 1L;

    private String requestSerialNo;
    private String responseCode;
    private String responseMessage;

    public String getRequestSerialNo() { return requestSerialNo; }
    public void setRequestSerialNo(String requestSerialNo) { this.requestSerialNo = requestSerialNo; }
    public String getResponseCode() { return responseCode; }
    public void setResponseCode(String responseCode) { this.responseCode = responseCode; }
    public String getResponseMessage() { return responseMessage; }
    public void setResponseMessage(String responseMessage) { this.responseMessage = responseMessage; }
}
