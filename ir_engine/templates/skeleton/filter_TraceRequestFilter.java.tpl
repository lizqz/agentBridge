package ${package};

import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;

/** 中性追踪过滤器占位。 */
public class TraceRequestFilter implements RequestFilter {
    @Override
    public void before(TransportRequest request) {
        // TODO(接入): 写入行内追踪上下文。
    }

    @Override
    public void after(TransportRequest request, TransportResponse response) {
        // TODO(接入): 清理行内追踪上下文。
    }
}
