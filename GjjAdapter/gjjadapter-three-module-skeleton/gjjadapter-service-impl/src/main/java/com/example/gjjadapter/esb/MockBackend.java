package com.example.gjjadapter.esb;

import com.example.gjjadapter.manager.DownstreamClient;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** 可注入响应的本地 Mock；不包含真实地址、接口名或内部字段。 */
public class MockBackend implements DownstreamClient {
    private final Map<String, Object> responseTemplate;

    public MockBackend() {
        this(Collections.<String, Object>emptyMap());
    }

    public MockBackend(Map<String, Object> responseTemplate) {
        this.responseTemplate = new LinkedHashMap<>(responseTemplate);
    }

    @Override
    public Map<String, Object> exchange(
            String address, String transactionCode, Map<String, Object> request) {
        return new LinkedHashMap<>(responseTemplate);
    }
}
