package com.example.adapter.adaptation;

import com.example.adapter.config.RegionProfile;
import java.util.Map;

/** 仅从 RegionProfile 取码表的配置化码值适配器。 */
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
        Map<String, String> table = profile.codeTable(dimension);
        String targetCode = table.get(sourceCode);
        if (targetCode == null) {
            throw new IllegalArgumentException(
                    "码值维度 " + dimension + " 中不存在源码 " + sourceCode);
        }
        return targetCode;
    }
}
