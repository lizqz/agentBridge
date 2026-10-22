package com.example.gjjadapter.api;

import com.example.gjjadapter.in.OperateRequest;
import com.example.gjjadapter.out.OperateResponse;

/** 操作类服务契约。 */
public interface OperateApi {
    OperateResponse operate(OperateRequest request);
}
