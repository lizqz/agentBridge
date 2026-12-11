package ${package};

import ${base_package}.impl.${interact_class};
import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
${extra_imports}

/** ${api_method} 控制器；IR 通讯决策对应的 hades REST 入口。 */
${class_annotations}
public class ${entry_class} {
    /** 交易码常量，用于路由识别与自动化测试定位。 */
    public static final String TRANSACTION_CODE = ${transaction_code};
    /** 通讯元数据快照（入口路径、方法、内容类型等）。 */
    public static final String COMMUNICATION = ${communication_json};

    private static final Logger LOGGER = LoggerFactory.getLogger(${entry_class}.class);

    private final ${interact_class} interact;

    /** 构造器注入：既供 Spring 装配控制器，也让 socket 注册代码可直接 new。 */
    public ${entry_class}(${interact_class} interact) {
        this.interact = interact;
    }

${method_annotations}
    public ${response_class} ${api_method}(${parameter_annotations}${request_class} request) {
        LOGGER.info("controller input transaction={} request={}", TRANSACTION_CODE, request);
${request_validation}        ${response_class} response = interact.${api_method}(request);
        LOGGER.info("controller output transaction={} response={}", TRANSACTION_CODE, response);
        return response;
    }
}
