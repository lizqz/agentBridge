package com.example.gjjadapter.manager;

import com.example.gjjadapter.excep.BusinessException;
import com.example.gjjadapter.excep.ErrorCode;
import com.example.gjjadapter.in.base.BaseRequest;
import com.example.gjjadapter.utils.CommonUtil;

/**
 * manager 四段模板：校验和流水准备、下游取数、业务黑盒、响应组装。
 */
public abstract class AbstractBizManager<Q extends BaseRequest, R, C>
        implements BizProcessor<C> {
    private final SerialNoGenerator serialNoGenerator;

    protected AbstractBizManager(SerialNoGenerator serialNoGenerator) {
        this.serialNoGenerator = serialNoGenerator;
    }

    public final R process(Q request) {
        validateRequest(request);
        String serialNo = serialNoGenerator.next(
                request.getRegionId(), request.getTransactionCode());
        C context = createContext(request, serialNo);
        callDownstream(context);
        bizProcessor(context);
        return assembleResponse(context);
    }

    protected void validateRequest(Q request) {
        if (request == null
                || CommonUtil.isBlank(request.getRegionId())
                || CommonUtil.isBlank(request.getTransactionCode())) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST);
        }
    }

    protected abstract C createContext(Q request, String serialNo);

    protected abstract void callDownstream(C context);

    protected abstract R assembleResponse(C context);
}
