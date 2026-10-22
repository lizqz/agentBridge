package com.example.adapter.example;

import com.example.adapter.adaptation.CodeMappingAdapter;
import com.example.adapter.adaptation.FieldMappingAdapter;
import com.example.adapter.adaptation.FormatAdapter;
import com.example.adapter.business.AbstractBizManager;
import com.example.adapter.business.BizProcessor;

/**
 * 示例业务 manager:展示"适配代码 vs 业务桩"的落地。
 *   callDownstream / assembleResponse = 适配代码(AI/配置生成);
 *   bizProcessor                      = 业务桩(人工写,勿由 AI 照抄)。
 */
public class ExampleTxManager
        extends AbstractBizManager<ExampleTxRequest, ExampleTxResponse, ExampleTxContext> {

    private FieldMappingAdapter fieldMapping;
    private CodeMappingAdapter codeMapping;
    private FormatAdapter formatAdapter;

    @Override
    protected ExampleTxContext newContext(ExampleTxRequest request, String serialNo) {
        ExampleTxContext ctx = new ExampleTxContext();
        ctx.setRequest(request);
        ctx.setSerialNo(serialNo);
        return ctx;
    }

    @Override
    protected void callDownstream(ExampleTxContext ctx) {
        // 适配代码:字段映射组下游请求 → 码值映射 → 调下游 → 取回数据写 ctx
        // fieldMapping.map(ctx.getRequest(), downstreamReq);
        // String target = codeMapping.map("certType", ctx.getRequest().getCertType());
        // ctx.setDownstreamData(downstreamClient.call(downstreamReq));
        // TODO(生成)
    }

    @Override
    protected BizProcessor<ExampleTxContext> bizProcessor() {
        // 业务桩:地区无关的纯业务(如本息计算),人工实现,不由 AI 照抄
        return ctx -> { /* TODO(人工业务) */ };
    }

    @Override
    protected ExampleTxResponse assembleResponse(ExampleTxContext ctx) {
        // 适配代码:字段/码值/格式映射 → 组响应报文
        // TODO(生成)
        return new ExampleTxResponse();
    }
}
