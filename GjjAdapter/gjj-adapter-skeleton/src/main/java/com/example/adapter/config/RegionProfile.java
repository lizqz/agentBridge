package com.example.adapter.config;

import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 地区档案 —— 每对接一个中心一套:加解密方案+密钥、编码、字段映射、码值映射、开关位、下游地址。
 * 把"随地区变的东西"全收敛到这里,上层代码不变。对标真实工程分散在配置中心的各项。
 */
public class RegionProfile {
    private String regionId;
    private boolean encryptionEnabled;
    private String peerPublicKey;
    private String selfPrivateKey;
    private String staticSm4Key;
    private String charset = "UTF-8";
    private String nodeNo;
    private String downstreamAddress;
    private final AtomicLong serialSequence = new AtomicLong();
    private final Map<String, String> cryptoSchemeByTx = new LinkedHashMap<>();
    private final Map<String, String> cryptoParameters = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> fieldMappingRules = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> codeTables = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> codeLabels = new LinkedHashMap<>();
    private final Map<String, String> formatRules = new LinkedHashMap<>();
    private final Map<String, String> endpointPaths = new LinkedHashMap<>();
    private final Map<String, String> configuredValues = new LinkedHashMap<>();

    public String getRegionId() { return regionId; }
    public void setRegionId(String regionId) { this.regionId = regionId; }

    public boolean isEncryptionEnabled() { return encryptionEnabled; }
    public void setEncryptionEnabled(boolean encryptionEnabled) { this.encryptionEnabled = encryptionEnabled; }
    public String getPeerPublicKey() { return peerPublicKey; }
    public void setPeerPublicKey(String peerPublicKey) { this.peerPublicKey = peerPublicKey; }
    public String getSelfPrivateKey() { return selfPrivateKey; }
    public void setSelfPrivateKey(String selfPrivateKey) { this.selfPrivateKey = selfPrivateKey; }
    public String getStaticSm4Key() { return staticSm4Key; }
    public void setStaticSm4Key(String staticSm4Key) { this.staticSm4Key = staticSm4Key; }
    public String getCharset() { return charset; }
    public void setCharset(String charset) { this.charset = charset; }
    public String getNodeNo() { return nodeNo; }
    public void setNodeNo(String nodeNo) { this.nodeNo = nodeNo; }
    public String getDownstreamAddress() { return downstreamAddress; }
    public void setDownstreamAddress(String downstreamAddress) { this.downstreamAddress = downstreamAddress; }

    /** 某交易用哪套加解密方案(ENVELOPE_SM2_SM4 / STATIC_SM4_ECB / ...)。 */
    public String cryptoScheme(String txCode) { return cryptoSchemeByTx.get(txCode); }
    public void putCryptoScheme(String txCode, String scheme) { cryptoSchemeByTx.put(txCode, scheme); }
    public void putCryptoParameter(String name, String value) { cryptoParameters.put(name, value); }
    public String cryptoParameter(String name) { return cryptoParameters.get(name); }

    public void putFieldMappings(String name, Map<String, String> mappings) {
        fieldMappingRules.put(name, new LinkedHashMap<>(mappings));
    }

    public Map<String, String> fieldMappings(String name) {
        Map<String, String> mappings = fieldMappingRules.get(name);
        return mappings == null ? Collections.<String, String>emptyMap()
                : Collections.unmodifiableMap(mappings);
    }

    public void putIdentityCode(String dimension, String code, String label) {
        putCodeMapping(dimension, code, code, label);
    }

    public void putCodeMapping(String dimension, String sourceCode, String targetCode, String label) {
        codeTables.computeIfAbsent(dimension, key -> new LinkedHashMap<>()).put(sourceCode, targetCode);
        codeLabels.computeIfAbsent(dimension, key -> new LinkedHashMap<>()).put(sourceCode, label);
    }

    public Map<String, String> codeTable(String dimension) {
        Map<String, String> table = codeTables.get(dimension);
        return table == null ? Collections.<String, String>emptyMap()
                : Collections.unmodifiableMap(table);
    }

    public String codeLabel(String dimension, String code) {
        Map<String, String> labels = codeLabels.get(dimension);
        return labels == null ? null : labels.get(code);
    }

    public void putFormatRule(String name, String value) { formatRules.put(name, value); }
    public String formatRule(String name) { return formatRules.get(name); }
    public void putEndpointPath(String txCode, String path) { endpointPaths.put(txCode, path); }
    public String endpointPath(String txCode) { return endpointPaths.get(txCode); }
    public void putConfiguredValue(String name, String value) { configuredValues.put(name, value); }
    public String configuredValue(String name) { return configuredValues.get(name); }

    /** 文档规则:5 位节点号 + yyMMdd + 9 位顺序号。 */
    public String nextSerialNo() {
        if (nodeNo == null || nodeNo.trim().isEmpty()) {
            throw new IllegalStateException("未配置中心节点号");
        }
        String digits = nodeNo.startsWith("C") ? nodeNo.substring(1) : nodeNo;
        if (digits.length() != 5) {
            throw new IllegalStateException("中心节点号去掉前缀后必须为 5 位");
        }
        long sequence = serialSequence.updateAndGet(value -> value >= 999999999L ? 1L : value + 1L);
        return digits + LocalDate.now().format(DateTimeFormatter.ofPattern("yyMMdd"))
                + String.format("%09d", sequence);
    }
}
