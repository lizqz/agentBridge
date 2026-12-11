package ${package};

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 地区配置总入口。编码、字段映射、码值、开关和下游地址必须收敛到这里。
 */
public class RegionProfile {
    private String regionId;
${crypto_profile_fields}
    private String charset = "UTF-8";
    private String messageFormat = "JSON";
    private String downstreamAddress;
    private final Map<String, Map<String, String>> fieldMappings = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> codeMappings = new LinkedHashMap<>();
    private final Map<String, String> formatRules = new LinkedHashMap<>();
    private final Map<String, String> configuredValues = new LinkedHashMap<>();

    public String getRegionId() { return regionId; }
    public void setRegionId(String regionId) { this.regionId = regionId; }
${crypto_profile_methods}
    public String getCharset() { return charset; }
    public void setCharset(String charset) { this.charset = charset; }
    public String getMessageFormat() { return messageFormat; }
    public void setMessageFormat(String messageFormat) { this.messageFormat = messageFormat; }
    public String getDownstreamAddress() { return downstreamAddress; }
    public void setDownstreamAddress(String downstreamAddress) { this.downstreamAddress = downstreamAddress; }

    public void putFieldMappings(String name, Map<String, String> mappings) {
        fieldMappings.put(name, new LinkedHashMap<>(mappings));
    }

    public Map<String, String> fieldMappings(String name) {
        Map<String, String> mappings = fieldMappings.get(name);
        return mappings == null ? Collections.<String, String>emptyMap()
                : Collections.unmodifiableMap(mappings);
    }

    public void putCodeMapping(String dimension, String sourceCode, String targetCode) {
        Map<String, String> table = codeMappings.get(dimension);
        if (table == null) {
            table = new LinkedHashMap<>();
            codeMappings.put(dimension, table);
        }
        table.put(sourceCode, targetCode);
    }

    public Map<String, String> codeMappings(String dimension) {
        Map<String, String> mappings = codeMappings.get(dimension);
        return mappings == null ? Collections.<String, String>emptyMap()
                : Collections.unmodifiableMap(mappings);
    }

    public void putFormatRule(String name, String rule) { formatRules.put(name, rule); }
    public String formatRule(String name) { return formatRules.get(name); }
    public void putConfiguredValue(String name, String value) { configuredValues.put(name, value); }
    public String configuredValue(String name) { return configuredValues.get(name); }
}