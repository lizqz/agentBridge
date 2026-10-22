package com.example.gjjadapter.manager;

/** 业务黑盒桩接口；实现只能由人工按已确认的业务规则填写。 */
public interface BizProcessor<C> {
    void bizProcessor(C context);
}
