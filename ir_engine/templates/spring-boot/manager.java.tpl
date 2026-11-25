package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};
import ${base_package}.repository.${repository_class};
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
${token_imports}
/** 交易业务入口；只依赖 Repository，人工业务规则写在 Managed 区域。 */
@Service
public final class ${manager_class} {
    private static final Logger LOGGER = LoggerFactory.getLogger(${manager_class}.class);

    private final ${repository_class} repository;${token_fields}

    public ${manager_class}(${repository_class} repository${token_ctor_params}) {
        this.repository = repository;${token_ctor_assign}
    }

    public ${response_class} process(${request_class} request) {
        LOGGER.info("交易 {} 开始", ${transaction_code_java});
${token_guard}        ${response_class} response = repository.load(request);
        bizProcess(request, response);
        return response;
    }

    /** 人工填写已确认的业务规则；生成节点不得写入业务判断或计算。 */
    public void bizProcess(${request_class} request, ${response_class} response) {
        // ir-engine:managed:start business-stub
        // TODO(人工业务)
        // ir-engine:managed:end
    }
}