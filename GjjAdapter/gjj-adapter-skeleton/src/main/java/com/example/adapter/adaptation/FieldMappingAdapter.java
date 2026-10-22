package com.example.adapter.adaptation;

/**
 * 字段映射适配器 —— 源报文字段 <-> 下游请求字段 <-> 响应报文字段(三段映射)。
 * 适配 seam:随地区/接口变,是 AI / 配置生成的主要落点之一。
 */
public interface FieldMappingAdapter {
    /** 按映射规则把 source 的字段搬到 target。规则可来自配置(每地区一套)。 */
    void map(Object source, Object target);
}
