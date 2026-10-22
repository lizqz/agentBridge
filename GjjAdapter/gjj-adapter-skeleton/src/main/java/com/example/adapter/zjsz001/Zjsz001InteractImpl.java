package com.example.adapter.zjsz001;

import com.example.adapter.orchestration.AbstractInteractTemplate;

/** ZJSZ001 薄交互层。 */
public class Zjsz001InteractImpl
        extends AbstractInteractTemplate<Zjsz001Request, Zjsz001Response> {
    private final Zjsz001Manager manager;
    private final String failureCode;

    public Zjsz001InteractImpl(Zjsz001Manager manager, String failureCode) {
        this.manager = manager;
        this.failureCode = failureCode;
    }

    @Override
    protected Zjsz001Response doBusiness(Zjsz001Request request) {
        return manager.execute(request);
    }

    @Override
    protected Zjsz001Response newResponse() {
        return new Zjsz001Response();
    }

    @Override
    protected Zjsz001Response onError(
            Exception error, Zjsz001Request request, Zjsz001Response response) {
        copyHeader(request, response);
        response.setJYJG(failureCode);
        response.setJGMS("系统处理失败");
        return response;
    }

    private void copyHeader(Zjsz001Request request, Zjsz001Response response) {
        if (request != null) {
            response.setZXBH(request.getZXBH());
            response.setYHBH(request.getYHBH());
            response.setFSLSH(request.getFSLSH());
            response.setJYDM(request.getJYDM());
        }
    }
}
