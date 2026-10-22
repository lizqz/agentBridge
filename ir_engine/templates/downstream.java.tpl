package ${package};

import java.util.Map;

/** 下游边界。具体协议调用由后续人工或专门任务实现。 */
public interface DownstreamClient {
    Map<String, Object> invoke(String transactionCode, Map<String, Object> request);
}
