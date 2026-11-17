package ${package};

import java.util.logging.Logger;

/** Interact 模板：统一出入参日志和 manager 委托。 */
public abstract class AbstractInteractTemplate<Q, R> {
    private static final Logger LOGGER = Logger.getLogger(
            AbstractInteractTemplate.class.getName());

    public final R execute(Q request) {
        LOGGER.fine("Interact input: " + String.valueOf(request));
        R response = invokeManager(request);
        if (response == null) {
            throw new IllegalStateException("manager 返回结果不能为空");
        }
        LOGGER.fine("Interact output: " + String.valueOf(response));
        return response;
    }

    protected abstract R invokeManager(Q request);
}