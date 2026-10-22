package com.example.adapter.business;

/**
 * 业务编排模板(把真实工程 manager 的九步抽象为四段):
 *   校验 → 流水号 → [下游适配器:取数] → [业务黑盒桩:算] → [响应组装适配器:组报文]
 * ★关键切分:
 *   - 下游适配 / 响应组装 = 适配代码(字段+码值+格式映射,随地区变,AI/配置生成);
 *   - 业务处理           = 业务代码(地区无关,留桩人工写)。
 */
public abstract class AbstractBizManager<REQ, RESP, CTX> {

    public final RESP execute(REQ request) {
        validate(request);                 // 校验
        String serialNo = nextSerialNo();  // 流水号
        CTX ctx = newContext(request, serialNo);
        callDownstream(ctx);               // [下游适配器] —— 适配代码(取数)
        bizProcessor().process(ctx);       // [业务黑盒桩] —— 业务代码(留桩)
        return assembleResponse(ctx);      // [响应组装适配器] —— 适配代码(组报文)
    }

    protected abstract CTX newContext(REQ request, String serialNo);
    /** 适配代码:组下游请求(字段映射)+ 调下游 + 取回数据,写入 ctx。 */
    protected abstract void callDownstream(CTX ctx);
    /** 业务代码:留桩,人工实现。 */
    protected abstract BizProcessor<CTX> bizProcessor();
    /** 适配代码:字段/码值/格式映射 + 报文序列化。 */
    protected abstract RESP assembleResponse(CTX ctx);

    protected void validate(REQ request) { /* TODO */ }
    protected String nextSerialNo() { return null; /* TODO: 20 位流水号 */ }
}
