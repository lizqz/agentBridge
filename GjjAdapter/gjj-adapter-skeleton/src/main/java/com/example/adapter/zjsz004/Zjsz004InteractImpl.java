package com.example.adapter.zjsz004;

import com.example.adapter.orchestration.AbstractInteractTemplate;

/** ZJSZ004 薄交互层。 */
public class Zjsz004InteractImpl
        extends AbstractInteractTemplate<Zjsz004Request, Zjsz004Response> {
    private final Zjsz004Manager manager;
    private final String failureCode;

    public Zjsz004InteractImpl(Zjsz004Manager manager, String failureCode) {
        this.manager = manager;
        this.failureCode = failureCode;
    }

    @Override
    protected Zjsz004Response doBusiness(Zjsz004Request request) {
        return manager.execute(request);
    }

    @Override
    protected Zjsz004Response newResponse() {
        return new Zjsz004Response();
    }

    @Override
    protected Zjsz004Response onError(
            Exception error, Zjsz004Request request, Zjsz004Response response) {
        copyHeader(request, response);
        response.setJYJG(failureCode);
        response.setJGMS("系统处理失败");
        return response;
    }

    private void copyHeader(Zjsz004Request request, Zjsz004Response response) {
        if (request != null) {
            response.setZXBH(request.getZXBH());
            response.setYHBH(request.getYHBH());
            response.setFSLSH(request.getFSLSH());
            response.setJYDM(request.getJYDM());
        }
    }
}
