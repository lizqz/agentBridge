package com.example.gjjadapter.in.base;

import java.io.Serializable;

/** 公共请求头；字段名称由具体接口文档替换或扩展。 */
public class BaseRequest implements Serializable {
    private static final long serialVersionUID = 1L;

    private String regionId;
    private String transactionCode;
    private String requestSerialNo;
    private String requestDate;
    private String requestTime;

    public String getRegionId() { return regionId; }
    public void setRegionId(String regionId) { this.regionId = regionId; }
    public String getTransactionCode() { return transactionCode; }
    public void setTransactionCode(String transactionCode) { this.transactionCode = transactionCode; }
    public String getRequestSerialNo() { return requestSerialNo; }
    public void setRequestSerialNo(String requestSerialNo) { this.requestSerialNo = requestSerialNo; }
    public String getRequestDate() { return requestDate; }
    public void setRequestDate(String requestDate) { this.requestDate = requestDate; }
    public String getRequestTime() { return requestTime; }
    public void setRequestTime(String requestTime) { this.requestTime = requestTime; }
}
