package ${package};

/** manager 四段模板：上下文创建、下游取数、业务黑盒、响应组装。 */
public abstract class AbstractBizManager<Q, R, C> implements BizProcessor<C> {
    private final SerialNoGenerator serialNoGenerator;

    protected AbstractBizManager(SerialNoGenerator serialNoGenerator) {
        this.serialNoGenerator = serialNoGenerator;
    }

    public final R process(Q request) {
        C context = createContext(request, "");
        callDownstream(context);
        bizProcessor(context);
        return assembleResponse(context);
    }

    protected abstract C createContext(Q request, String serialNo);

    protected abstract void callDownstream(C context);

    protected abstract R assembleResponse(C context);
}