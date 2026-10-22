package com.example.gjjadapter.config;

import com.example.gjjadapter.esb.EsbClient;
import com.example.gjjadapter.esb.MockBackend;
import com.example.gjjadapter.manager.DownstreamClient;
import com.example.gjjadapter.ws.cxf.interceptor.SoapClientInterceptor;
import java.util.Map;

/** 下游服务装配；本地默认使用 MockBackend。 */
public class DownstreamConstruct {
    public DownstreamClient mock(Map<String, Object> responseTemplate) {
        return new MockBackend(responseTemplate);
    }

    public DownstreamClient esb() {
        return new EsbClient(new SoapClientInterceptor());
    }
}
