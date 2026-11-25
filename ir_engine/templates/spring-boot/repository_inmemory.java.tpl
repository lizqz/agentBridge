package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};
import org.springframework.stereotype.Repository;

/** 内存数据源占位；替换为真实数据源即可，骨架不写业务计算。 */
@Repository
public class ${repository_inmemory_class} implements ${repository_class} {
    @Override
    public ${response_class} load(${request_class} request) {
        return new ${response_class}();
    }
}