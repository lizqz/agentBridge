package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};
import org.springframework.stereotype.Service;
${token_imports}
/** 交易编排入口；确定性编排在此，人工业务规则写在 Managed 区域。 */
@Service
public final class ${manager_class} {${token_fields}${constructor_block}

    public ${response_class} process(${request_class} request) {
${token_guard}        ${response_class} response = new ${response_class}();
${response_initializers}        bizProcess(request, response);
        return response;
    }

    /** 人工填写已确认的业务规则；生成节点不得写入业务判断或计算。 */
    public void bizProcess(${request_class} request, ${response_class} response) {
        // ir-engine:managed:start business-stub
        // TODO(人工业务)
        // ir-engine:managed:end
    }
}