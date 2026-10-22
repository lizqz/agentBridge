package com.example.adapter.zjsz002;

import com.example.adapter.orchestration.AbstractInteractTemplate;

/** ZJSZ002 薄交互层。 */
public class Zjsz002InteractImpl
        extends AbstractInteractTemplate<Zjsz002Request, Zjsz002Response> {
    private final Zjsz002Manager manager;
    private final String failureCode;

    public Zjsz002InteractImpl(Zjsz002Manager manager, String failureCode) {
        this.manager = manager;
        this.failureCode = failureCode;
    }

    @Override
    protected Zjsz002Response doBusiness(Zjsz002Request request) {
        return manager.execute(request);
    }

    @Override
    protected Zjsz002Response newResponse() {
        return new Zjsz002Response();
    }

    @Override
    protected Zjsz002Response onError(
            Exception error, Zjsz002Request request, Zjsz002Response response) {
        copyHeader(request, response);
        response.setJYJG(failureCode);
        response.setJGMS("系统处理失败");
        return response;
    }

    private void copyHeader(Zjsz002Request request, Zjsz002Response response) {
        if (request != null) {
            response.setZXBH(request.getZXBH());
            response.setYHBH(request.getYHBH());
            response.setFSLSH(request.getFSLSH());
            response.setJYDM(request.getJYDM());
        }
    }
}
