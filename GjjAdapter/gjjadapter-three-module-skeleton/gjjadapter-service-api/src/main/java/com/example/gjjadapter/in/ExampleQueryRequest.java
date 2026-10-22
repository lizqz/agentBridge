package com.example.gjjadapter.in;

import com.example.gjjadapter.in.base.BaseRequest;

/** 中性样例查询请求。 */
public class ExampleQueryRequest extends BaseRequest {
    private static final long serialVersionUID = 1L;

    private String referenceNo;
    private String categoryCode;

    public String getReferenceNo() { return referenceNo; }
    public void setReferenceNo(String referenceNo) { this.referenceNo = referenceNo; }
    public String getCategoryCode() { return categoryCode; }
    public void setCategoryCode(String categoryCode) { this.categoryCode = categoryCode; }
}
