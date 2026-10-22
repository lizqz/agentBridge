package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.impl.${interact_class};
import ${base_package}.out.${response_class};
${extra_imports}

/** IR 通讯决策对应的入口薄壳。 */
${class_annotations}
public final class ${entry_class} {
    public static final String TRANSACTION_CODE = ${transaction_code};
    public static final String COMMUNICATION = ${communication_json};

    private final ${interact_class} interact;

    public ${entry_class}(${interact_class} interact) {
        this.interact = interact;
    }

${method_annotations}
    public ${response_class} handle(${parameter_annotations}${request_class} request) {
        return interact.${api_method}(request);
    }
}
