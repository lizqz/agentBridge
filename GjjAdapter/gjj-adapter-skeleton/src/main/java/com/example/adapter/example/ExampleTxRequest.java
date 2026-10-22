package com.example.adapter.example;

/** 示例交易请求 DTO(对标 in-DTO)。字段由接口文档决定,这里仅示意。 */
public class ExampleTxRequest {
    private String bizNo;     // 业务主键(示意)
    private String certType;  // 证件类型码(示意,走 CodeMappingAdapter)
    public String getBizNo() { return bizNo; }
    public void setBizNo(String bizNo) { this.bizNo = bizNo; }
    public String getCertType() { return certType; }
    public void setCertType(String certType) { this.certType = certType; }
}
