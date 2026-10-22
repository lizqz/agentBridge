package com.example.gjjadapter.utils;

import com.example.gjjadapter.config.RegionProfile;
import java.util.Map;

/** 所有码表从 RegionProfile 读取。 */
public class ConfiguredCodeMappingAdapter implements CodeMappingAdapter {
    private final RegionProfile profile;

    public ConfiguredCodeMappingAdapter(RegionProfile profile) {
        this.profile = profile;
    }

    @Override
    public String map(String dimension, String sourceCode) {
        if (sourceCode == null || sourceCode.trim().isEmpty()) {
            return sourceCode;
        }
        Map<String, String> mappings = profile.codeMappings(dimension);
        String targetCode = mappings.get(sourceCode);
        if (targetCode == null) {
            throw new IllegalArgumentException("码值维度 " + dimension + " 未配置源码 " + sourceCode);
        }
        return targetCode;
    }
}
