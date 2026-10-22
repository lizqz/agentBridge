package com.example.adapter.zjsz003;

import com.example.adapter.orchestration.AbstractInteractTemplate;

/** ZJSZ003 薄交互层。 */
public class Zjsz003InteractImpl
        extends AbstractInteractTemplate<Zjsz003Request, Zjsz003Response> {
    private final Zjsz003Manager manager;
    private final String failureCode;

    public Zjsz003InteractImpl(Zjsz003Manager manager, String failureCode) {
        this.manager = manager;
        this.failureCode = failureCode;
    }

    @Override
    protected Zjsz003Response doBusiness(Zjsz003Request request) {
        return manager.execute(request);
    }

    @Override
    protected Zjsz003Response newResponse() {
        return new Zjsz003Response();
    }

    @Override
    protected Zjsz003Response onError(
            Exception error, Zjsz003Request request, Zjsz003Response response) {
        copyHeader(request, response);
        response.setJYJG(failureCode);
        response.setJGMS("系统处理失败");
        return response;
    }

    private void copyHeader(Zjsz003Request request, Zjsz003Response response) {
        if (request != null) {
            response.setZXBH(request.getZXBH());
            response.setYHBH(request.getYHBH());
            response.setFSLSH(request.getFSLSH());
            response.setJYDM(request.getJYDM());
        }
    }
}
