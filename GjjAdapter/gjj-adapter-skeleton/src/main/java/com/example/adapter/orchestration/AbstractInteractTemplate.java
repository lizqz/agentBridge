package com.example.adapter.orchestration;

/**
 * 交互模板(对标真实工程的 impl 六件套):
 *   (1)出入参日志 → (2)统一参数校验 → (3)可复用前置(如流水校验/号码转换,可选)
 *   → (4)委托业务 manager(唯一业务行)→ (5)统一异常兜底与错误码映射 → (6)返回
 * 薄壳:横切逻辑在此,业务全在 manager。子类只实现 doBusiness() 与可选前置/异常钩子。
 */
public abstract class AbstractInteractTemplate<REQ, RESP> {

    public final RESP handle(REQ request) {
        logInOut("请求", request);                 // (1)
        RESP response = newResponse();
        try {
            validate(request);                     // (2) 统一校验
            preProcess(request);                   // (3) 可复用前置(默认空)
            response = doBusiness(request);        // (4) 唯一业务行:委托 manager
        } catch (Exception e) {
            response = onError(e, request, response); // (5) 异常兜底 + 错误码映射
        }
        logInOut("响应", response);
        return response;                           // (6) 返回
    }

    protected abstract RESP doBusiness(REQ request); // (4) 子类委托对应 manager
    protected abstract RESP newResponse();

    protected void validate(REQ request) { /* TODO: 统一校验(基于 DTO 注解) */ }
    protected void preProcess(REQ request) { /* 覆盖以做流水校验/号码转换等 */ }
    protected RESP onError(Exception e, REQ request, RESP response) { return response; }
    protected void logInOut(String phase, Object payload) { /* TODO: log.info(phase, payload) */ }
}
