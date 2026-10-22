package ${package};

import ${base_package}.api.InteractApi;
import ${base_package}.in.ExampleQueryRequest;
import ${base_package}.out.ExampleQueryResponse;

/** 方法级路由：由接口方法直接确定交易，不维护交易码分发表。 */
public class MethodLevelRouter {
    private final InteractApi interactApi;

    public MethodLevelRouter(InteractApi interactApi) {
        this.interactApi = interactApi;
    }

    public ExampleQueryResponse exampleQuery(ExampleQueryRequest request) {
        return interactApi.exampleQuery(request);
    }
}
