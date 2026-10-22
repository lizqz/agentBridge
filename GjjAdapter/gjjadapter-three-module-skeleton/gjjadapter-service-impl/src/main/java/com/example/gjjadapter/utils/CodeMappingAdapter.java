package com.example.gjjadapter.utils;

/** 按配置维度执行源码到目标码映射。 */
public interface CodeMappingAdapter {
    String map(String dimension, String sourceCode);
}
