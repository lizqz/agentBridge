package ${package};

import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;

/** Socket 交易码路由的处理器。 */
public interface TransactionHandler {
    TransportResponse handle(TransportRequest request);
}
