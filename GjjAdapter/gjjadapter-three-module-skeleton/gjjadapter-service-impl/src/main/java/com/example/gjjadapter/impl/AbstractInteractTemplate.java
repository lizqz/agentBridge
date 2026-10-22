package com.example.gjjadapter.impl;

import com.example.gjjadapter.excep.BusinessException;
import com.example.gjjadapter.excep.ErrorCode;
import com.example.gjjadapter.in.base.BaseRequest;
import com.example.gjjadapter.out.base.BaseResponse;
import com.example.gjjadapter.utils.CommonUtil;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Interact 六件套：出入参日志、统一校验、可复用前置、manager 委托、
 * 异常与错误码映射、标准响应返回。
 */
public abstract class AbstractInteractTemplate<Q extends BaseRequest, R extends BaseResponse> {
    private static final Logger LOGGER = Logger.getLogger(
            AbstractInteractTemplate.class.getName());

    public final R execute(Q request) {
        logInput(request);
        R response;
        try {
            validateRequest(request);
            preProcess(request);
            response = invokeManager(request);
            if (response == null) {
                throw new IllegalStateException("manager 返回结果不能为空");
            }
            fillSuccessIfAbsent(response);
        } catch (BusinessException error) {
            response = failure(request, error.getErrorCode(), error.getMessage());
        } catch (RuntimeException error) {
            LOGGER.log(Level.WARNING, "交易处理异常", error);
            response = failure(request, ErrorCode.SYSTEM_ERROR,
                    ErrorCode.SYSTEM_ERROR.getMessage());
        }
        logOutput(response);
        return response;
    }

    protected void validateRequest(Q request) {
        if (request == null
                || CommonUtil.isBlank(request.getRegionId())
                || CommonUtil.isBlank(request.getTransactionCode())) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST);
        }
    }

    protected void preProcess(Q request) {
        // TODO(接入): 按需挂接流水校验、号码转换等可复用前置处理。
    }

    protected abstract R invokeManager(Q request);

    protected abstract R newResponse();

    private R failure(Q request, ErrorCode errorCode, String message) {
        R response = newResponse();
        if (request != null) {
            response.setRequestSerialNo(request.getRequestSerialNo());
        }
        response.setResponseCode(errorCode.getCode());
        response.setResponseMessage(message);
        return response;
    }

    private void fillSuccessIfAbsent(R response) {
        if (CommonUtil.isBlank(response.getResponseCode())) {
            response.setResponseCode(ErrorCode.SUCCESS.getCode());
            response.setResponseMessage(ErrorCode.SUCCESS.getMessage());
        }
    }

    private void logInput(Q request) {
        LOGGER.fine("Interact input: " + String.valueOf(request));
    }

    private void logOutput(R response) {
        LOGGER.fine("Interact output: " + String.valueOf(response));
    }
}
