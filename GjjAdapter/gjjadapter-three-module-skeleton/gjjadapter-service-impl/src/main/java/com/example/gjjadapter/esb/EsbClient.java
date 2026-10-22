package com.example.gjjadapter.esb;

import com.example.gjjadapter.manager.DownstreamClient;
import com.example.gjjadapter.ws.cxf.interceptor.SoapClientInterceptor;
import java.util.Map;

/** ESB/SOAP 下游客户端占位，不包含真实服务地址和接口字段。 */
public class EsbClient implements DownstreamClient {
    private final SoapClientInterceptor interceptor;

    public EsbClient(SoapClientInterceptor interceptor) {
        this.interceptor = interceptor;
    }

    @Override
    public Map<String, Object> exchange(
            String address, String transactionCode, Map<String, Object> request) {
        interceptor.beforeSend(String.valueOf(request));
        throw new UnsupportedOperationException("TODO(接入): 使用 CXF 调用配置中的 ESB 地址");
    }
}
