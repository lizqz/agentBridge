package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.impl.${interact_class};
import ${base_package}.out.${response_class};
${extra_imports}

/** ${api_method} 控制器 —— IR 通讯决策对应的 Spring REST 入口。 */
${class_annotations}
public class ${entry_class} {
    /** 交易码常量，用于路由识别与自动化测试定位。 */
    public static final String TRANSACTION_CODE = ${transaction_code};
    /** 通讯元数据快照（入口路径、方法、内容类型等）。 */
    public static final String COMMUNICATION = ${communication_json};

    private final ${interact_class} interact;

    public ${entry_class}(${interact_class} interact) {
        this.interact = interact;
    }

${method_annotations}
    public ${response_class} ${api_method}(${parameter_annotations}${request_class} request) {
${request_validation}        return interact.${api_method}(request);
    }
}
