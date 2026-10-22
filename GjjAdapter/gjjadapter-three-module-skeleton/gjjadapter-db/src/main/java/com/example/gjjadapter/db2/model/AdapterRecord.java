package com.example.gjjadapter.db2.model;

import java.io.Serializable;
import java.util.Date;

/**
 * 中性数据库实体占位。
 * ExampleQuery 默认不落库；接入具体文档并确认表结构后再替换字段。
 */
public class AdapterRecord implements Serializable {
    private static final long serialVersionUID = 1L;

    private Long id;
    private String transactionCode;
    private String requestSerialNo;
    private String payload;
    private Date createdAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }
    public String getTransactionCode() { return transactionCode; }
    public void setTransactionCode(String transactionCode) { this.transactionCode = transactionCode; }
    public String getRequestSerialNo() { return requestSerialNo; }
    public void setRequestSerialNo(String requestSerialNo) { this.requestSerialNo = requestSerialNo; }
    public String getPayload() { return payload; }
    public void setPayload(String payload) { this.payload = payload; }
    public Date getCreatedAt() { return createdAt; }
    public void setCreatedAt(Date createdAt) { this.createdAt = createdAt; }
}
