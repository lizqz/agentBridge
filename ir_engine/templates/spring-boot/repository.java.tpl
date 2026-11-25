package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.out.${response_class};

/** 交易数据源抽象；内存实现、数据库或下游调用由接入方替换。 */
public interface ${repository_class} {
    ${response_class} load(${request_class} request);
}