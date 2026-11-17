package ${package};

import ${base_package}.api.InteractApi;

/** 方法级路由扩展点；具体交易方法由行内框架或手写适配补充。 */
public class MethodLevelRouter {
    private final InteractApi interactApi;

    public MethodLevelRouter(InteractApi interactApi) {
        this.interactApi = interactApi;
    }

    public InteractApi getInteractApi() {
        return interactApi;
    }
}