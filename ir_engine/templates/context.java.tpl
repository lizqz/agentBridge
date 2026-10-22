package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};

/** 交易编排上下文，不扩展接口字段。 */
public final class ${context_class} {
    private final ${request_class} request;
    private final ${response_class} response;

    public ${context_class}(${request_class} request, ${response_class} response) {
        this.request = request;
        this.response = response;
    }

    public ${request_class} getRequest() {
        return request;
    }

    public ${response_class} getResponse() {
        return response;
    }
}
