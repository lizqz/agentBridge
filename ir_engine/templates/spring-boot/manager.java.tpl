package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};
import org.springframework.stereotype.Service;

/** 交易编排入口；人工业务规则只能填写到明确的业务空桩。 */
@Service
public final class ${manager_class} {
    public ${response_class} process(${request_class} request) {
        ${context_class} context = new ${context_class}(request, new ${response_class}());
        ${method_name}(context);
        return context.getResponse();
    }

    /** ${responsibility} */
    public void ${method_name}(${context_class} context) {
        // ir-engine:managed:start business-stub
        // TODO(人工业务)
        // ir-engine:managed:end
    }
}