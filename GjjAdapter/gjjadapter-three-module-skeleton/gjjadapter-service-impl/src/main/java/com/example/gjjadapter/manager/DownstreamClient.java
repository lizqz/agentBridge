package com.example.gjjadapter.manager;

import java.util.Map;

/** 对 ESB、SOAP 或 Socket 下游的中性调用抽象。 */
public interface DownstreamClient {
    Map<String, Object> exchange(
            String address, String transactionCode, Map<String, Object> request);
}
