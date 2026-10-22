package com.example.adapter.adaptation;

/**
 * 码值映射适配器 —— 源系统码 <-> 目标系统码(如证件类型、还款方式、交易类型)。
 * 适配 seam:每地区一套码表,配置化;实操中多为直接引用接口文档给定的码表。
 */
public interface CodeMappingAdapter {
    /** 在指定维度(dimension,如 "certType")下,把 sourceCode 映射为目标码。 */
    String map(String dimension, String sourceCode);
}
