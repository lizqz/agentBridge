package ${package};

import ${base_package}.api.${contract_class};
import ${base_package}.manager.${manager_class};
import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};
import org.springframework.stereotype.Service;

/** API 薄壳，只委托给交易 manager。 */
@Service
public final class ${interact_class} implements ${contract_class}.${transaction_contract} {
    private final ${manager_class} manager;

    public ${interact_class}(${manager_class} manager) {
        this.manager = manager;
    }

    @Override
    public ${response_class} ${api_method}(${request_class} request) {
        return manager.process(request);
    }
}