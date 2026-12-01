package ${package};

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 地区配置总入口。加密、密钥、编码、字段映射、码值、开关和下游地址必须收敛到这里。
 */
public class RegionProfile {
    private String regionId;
    private boolean encryptionEnabled;
    private String peerPublicKey;
    private String selfPrivateKey;
    private String staticSm4Key;
    private String aesKey;
    private String desEdeKey;
    private String cryptoIv;
    private String charset = "UTF-8";
    private String messageFormat = "JSON";
    private String downstreamAddress;
    private final Map<String, String> cryptoSchemes = new LinkedHashMap<>();
    private final Map<String, String> cryptoAlgorithms = new LinkedHashMap<>();
    private final Map<String, String> cryptoModes = new LinkedHashMap<>();
    private final Map<String, String> cryptoPaddings = new LinkedHashMap<>();
    private final Map<String, String> cryptoIvPolicies = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> fieldMappings = new LinkedHashMap<>();
    private final Map<String, Map<String, String>> codeMappings = new LinkedHashMap<>();
    private final Map<String, String> formatRules = new LinkedHashMap<>();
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
    public String getAesKey() { return aesKey; }
    public void setAesKey(String aesKey) { this.aesKey = aesKey; }
    public String getDesEdeKey() { return desEdeKey; }
    public void setDesEdeKey(String desEdeKey) { this.desEdeKey = desEdeKey; }
    public String getCryptoIv() { return cryptoIv; }
    public void setCryptoIv(String cryptoIv) { this.cryptoIv = cryptoIv; }
    public String getCharset() { return charset; }
    public void setCharset(String charset) { this.charset = charset; }
    public String getMessageFormat() { return messageFormat; }
    public void setMessageFormat(String messageFormat) { this.messageFormat = messageFormat; }
    public String getDownstreamAddress() { return downstreamAddress; }
    public void setDownstreamAddress(String downstreamAddress) { this.downstreamAddress = downstreamAddress; }

    public void putCryptoScheme(String transactionCode, String scheme) {
        cryptoSchemes.put(transactionCode, scheme);
    }

    public String cryptoScheme(String transactionCode) {
        return cryptoSchemes.get(transactionCode);
    }

    public void putCryptoAlgorithm(
            String transactionCode, String algorithm, String mode, String padding) {
        cryptoAlgorithms.put(transactionCode, algorithm);
        cryptoModes.put(transactionCode, mode);
        cryptoPaddings.put(transactionCode, padding);
    }

    public String cryptoAlgorithm(String transactionCode) {
        return cryptoAlgorithms.get(transactionCode);
    }

    public String cryptoMode(String transactionCode) {
        return cryptoModes.get(transactionCode);
    }

    public String cryptoPadding(String transactionCode) {
        return cryptoPaddings.get(transactionCode);
    }

    public void putCryptoIvPolicy(String transactionCode, String policy) {
        cryptoIvPolicies.put(transactionCode, policy);
    }

    public String cryptoIvPolicy(String transactionCode) {
        return cryptoIvPolicies.get(transactionCode);
    }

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
