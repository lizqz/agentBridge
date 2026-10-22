package com.example.gjjadapter.impl;

import com.example.gjjadapter.api.InteractApi;
import com.example.gjjadapter.constent.Const;
import com.example.gjjadapter.excep.BusinessException;
import com.example.gjjadapter.excep.ErrorCode;
import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.manager.ExampleQueryManager;
import com.example.gjjadapter.out.ExampleQueryResponse;

/** ExampleQuery 的薄壳实现，业务编排只委托给对应 manager。 */
public class ExampleQueryInteractImpl
        extends AbstractInteractTemplate<ExampleQueryRequest, ExampleQueryResponse>
        implements InteractApi {
    private final ExampleQueryManager manager;

    public ExampleQueryInteractImpl(ExampleQueryManager manager) {
        this.manager = manager;
    }

    @Override
    public ExampleQueryResponse exampleQuery(ExampleQueryRequest request) {
        return execute(request);
    }

    @Override
    protected void validateRequest(ExampleQueryRequest request) {
        super.validateRequest(request);
        if (!Const.TX_A.equals(request.getTransactionCode())) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST, "交易码与方法不匹配");
        }
    }

    @Override
    protected ExampleQueryResponse invokeManager(ExampleQueryRequest request) {
        return manager.process(request);
    }

    @Override
    protected ExampleQueryResponse newResponse() {
        return new ExampleQueryResponse();
    }
}
