package ${package};

import ${base_package}.api.${contract_class};
import ${base_package}.excep.BusinessException;
import ${base_package}.excep.ErrorCode;
import ${base_package}.in.${request_class};
import ${base_package}.manager.${manager_class};
import ${base_package}.out.${response_class};
import ${base_package}.utils.SensitiveLog;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

/** API 薄壳，统一记录脱敏入出参并处理业务/系统异常。 */
@Service
public final class ${interact_class} implements ${contract_class}.${transaction_contract} {
    private static final Logger LOGGER = LoggerFactory.getLogger(${interact_class}.class);
    private static final String TRANSACTION_CODE = ${transaction_code_java};

    private final ${manager_class} manager;

    public ${interact_class}(${manager_class} manager) {
        this.manager = manager;
    }

    @Override
    public ${response_class} ${api_method}(${request_class} request) {
        ${response_class} response = new ${response_class}();
        long startedAt = System.currentTimeMillis();
        LOGGER.info(
                "service input transaction={} request={}",
                TRANSACTION_CODE,
                SensitiveLog.json(request));
        try {
            response = manager.process(request);
        } catch (BusinessException error) {
            LOGGER.warn(
                    "service business error transaction={} durationMs={} code={} message={}",
                    TRANSACTION_CODE,
                    System.currentTimeMillis() - startedAt,
                    error.getErrorCode().getCode(),
                    error.getMessage());
${business_error_assignments}
        } catch (Exception error) {
            LOGGER.error(
                    "service error transaction={} durationMs={}",
                    TRANSACTION_CODE,
                    System.currentTimeMillis() - startedAt,
                    error);
${system_error_assignments}
        }
        LOGGER.info(
                "service output transaction={} durationMs={} response={}",
                TRANSACTION_CODE,
                System.currentTimeMillis() - startedAt,
                SensitiveLog.json(response));
        return response;
    }
}