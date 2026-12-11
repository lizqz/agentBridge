package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.impl.${interact_class};
import ${base_package}.out.${response_class};
import ${base_package}.utils.MessageCodec;
import ${base_package}.utils.${codec_class};
${extra_imports}

/**
 * ${api_method} 控制器 —— 原始报文入口。
 *
 * <p>加解密已上移到传输层 CryptoMessageAdvice，这里只负责报文与 DTO 的互转。
 */
${class_annotations}
public class ${entry_class} {
    /** 交易码常量，用于路由识别与自动化测试定位。 */
    public static final String TRANSACTION_CODE = ${transaction_code};
    /** 通讯元数据快照（入口路径、方法、内容类型等）。 */
    public static final String COMMUNICATION = ${communication_json};

    private final ${interact_class} interact;
    private final MessageCodec codec = new ${codec_class}();

    public ${entry_class}(${interact_class} interact) {
        this.interact = interact;
    }

${method_annotations}
    public String ${api_method}(@RequestBody String rawBody) {
        ${request_class} request = codec.decode(rawBody, ${request_class}.class);
${request_validation}        ${response_class} result = interact.${api_method}(request);
        return codec.encode(result, TRANSACTION_CODE);
    }
}
