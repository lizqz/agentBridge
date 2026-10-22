package com.example.gjjadapter.socket;

import com.example.gjjadapter.controller.TransportRequest;
import com.example.gjjadapter.controller.TransportResponse;

/** Socket 交易码路由的处理器。 */
public interface TransactionHandler {
    TransportResponse handle(TransportRequest request);
}
