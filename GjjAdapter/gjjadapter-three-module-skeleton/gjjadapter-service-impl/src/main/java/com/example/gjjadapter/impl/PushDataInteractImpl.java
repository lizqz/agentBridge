package com.example.gjjadapter.impl;

import com.example.gjjadapter.api.PushDataApi;
import com.example.gjjadapter.in.PushDataRequest;
import com.example.gjjadapter.out.PushDataResponse;

/** 推送服务实现占位；按接口文档为每笔推送交易增加对应 manager。 */
public class PushDataInteractImpl implements PushDataApi {
    @Override
    public PushDataResponse push(PushDataRequest request) {
        throw new UnsupportedOperationException("TODO(接入): 实现推送交易");
    }
}
