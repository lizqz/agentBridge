package ${package};

import ${base_package}.api.${contract_class};
import ${base_package}.constant.ErrCodeEnum;
import ${base_package}.in.${request_class};
import ${base_package}.manager.${manager_class};
import ${base_package}.out.${response_class};
import com.czb.hades.common.exception.BizFailureException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

/** API 薄壳，统一处理 hades 业务异常与系统异常。 */
@Service
public class ${interact_class} implements ${contract_class}.${transaction_contract} {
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
        LOGGER.info("service input transaction={} request={}", TRANSACTION_CODE, request);
        try {
            response = manager.process(request);
        } catch (BizFailureException error) {
            LOGGER.warn(
                    "service business error transaction={} durationMs={} message={}",
                    TRANSACTION_CODE,
                    System.currentTimeMillis() - startedAt,
                    error.getErrMsg());
            response.setErrCode(error.getErrMsg());
            response.setErrMsg(error.getErrMsg());
        } catch (Exception error) {
            LOGGER.error(
                    "service error transaction={} durationMs={}",
                    TRANSACTION_CODE,
                    System.currentTimeMillis() - startedAt,
                    error);
            response.setErrCode(ErrCodeEnum.ErrCode.FAIL.getCode());
            response.setErrMsg(ErrCodeEnum.ErrCode.FAIL.getMsg());
        }
        LOGGER.info(
                "service output transaction={} durationMs={} response={}",
                TRANSACTION_CODE,
                System.currentTimeMillis() - startedAt,
                response);
        return response;
    }
}
