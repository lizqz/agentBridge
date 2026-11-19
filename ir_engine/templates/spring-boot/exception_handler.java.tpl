package ${package};

import ${base_package}.excep.BusinessException;
import ${base_package}.excep.ErrorCode;
import java.util.LinkedHashMap;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/** 统一异常出口；响应字段名由 IR 的响应结构推导，不硬编码文档字段。 */
@RestControllerAdvice
public class GlobalExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    @ExceptionHandler(BusinessException.class)
    public Map<String, Object> handleBusiness(BusinessException exception) {
        LOGGER.warn(
                "业务异常 code={} message={}",
                exception.getErrorCode().getCode(),
                exception.getMessage());
        return body(exception.getErrorCode().getCode(), exception.getMessage());
    }

    @ExceptionHandler(Exception.class)
    public Map<String, Object> handleUnexpected(Exception exception) {
        LOGGER.error("未预期异常", exception);
        return body(ErrorCode.SYSTEM_ERROR.getCode(), ErrorCode.SYSTEM_ERROR.getMessage());
    }

    private Map<String, Object> body(String code, String message) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put(${status_field_java}, code);
        body.put(${message_field_java}, message);
        return body;
    }
}