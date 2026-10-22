package com.example.gjjadapter.out;

import com.example.gjjadapter.out.base.BaseResponse;

/** 通用操作响应契约。 */
public class OperateResponse extends BaseResponse {
    private static final long serialVersionUID = 1L;

    private String result;

    public String getResult() { return result; }
    public void setResult(String result) { this.result = result; }
}
