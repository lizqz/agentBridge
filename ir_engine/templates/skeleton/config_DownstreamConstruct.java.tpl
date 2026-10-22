package ${package};

import ${base_package}.esb.EsbClient;
import ${base_package}.esb.MockBackend;
import ${base_package}.manager.DownstreamClient;
import ${base_package}.ws.cxf.interceptor.SoapClientInterceptor;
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
