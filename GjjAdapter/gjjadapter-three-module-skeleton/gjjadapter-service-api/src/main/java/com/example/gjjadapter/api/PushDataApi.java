package com.example.gjjadapter.api;

import com.example.gjjadapter.in.PushDataRequest;
import com.example.gjjadapter.out.PushDataResponse;

/** 推送类服务契约。 */
public interface PushDataApi {
    PushDataResponse push(PushDataRequest request);
}
