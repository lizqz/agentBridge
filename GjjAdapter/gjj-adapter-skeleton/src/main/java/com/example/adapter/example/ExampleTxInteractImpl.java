package com.example.adapter.example;

import com.example.adapter.orchestration.AbstractInteractTemplate;

/** 示例交互 impl:展示一笔交易怎么接入(薄壳 → 委托 manager)。 */
public class ExampleTxInteractImpl
        extends AbstractInteractTemplate<ExampleTxRequest, ExampleTxResponse> {

    private final ExampleTxManager manager = new ExampleTxManager();

    @Override
    protected ExampleTxResponse doBusiness(ExampleTxRequest request) {
        return manager.execute(request);
    }

    @Override
    protected ExampleTxResponse newResponse() { return new ExampleTxResponse(); }

    @Override
    protected void preProcess(ExampleTxRequest request) { /* 可选前置(如流水校验) */ }

    @Override
    protected ExampleTxResponse onError(Exception e, ExampleTxRequest req, ExampleTxResponse resp) {
        resp.setRtnCode("9999");
        resp.setRtnMessage("system error");
        return resp;
    }
}
