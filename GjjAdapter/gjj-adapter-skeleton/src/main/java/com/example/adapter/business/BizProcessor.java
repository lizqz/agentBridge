package com.example.adapter.business;

/**
 * 业务处理黑盒 —— 地区无关的纯业务(如本息计算)。★留桩,不由 AI 照抄。
 * 每笔交易的业务逻辑由开发人工实现;骨架只声明 seam。
 */
public interface BizProcessor<CTX> {
    /** 在已取到下游数据的上下文上执行业务计算,结果写回上下文。 */
    void process(CTX context);
}
