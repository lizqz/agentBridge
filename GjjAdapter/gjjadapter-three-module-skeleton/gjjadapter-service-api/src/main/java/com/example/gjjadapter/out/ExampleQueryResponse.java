package com.example.gjjadapter.out;

import com.example.gjjadapter.out.base.BaseResponse;

/** 中性样例查询响应。 */
public class ExampleQueryResponse extends BaseResponse {
    private static final long serialVersionUID = 1L;

    private String resultValue;

    public String getResultValue() { return resultValue; }
    public void setResultValue(String resultValue) { this.resultValue = resultValue; }
}
