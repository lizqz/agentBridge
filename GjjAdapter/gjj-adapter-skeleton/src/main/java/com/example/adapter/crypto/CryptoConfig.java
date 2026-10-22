package com.example.adapter.crypto;

import com.example.adapter.config.RegionProfile;

/**
 * 加解密装配:按地区/交易选择 CryptoProvider 并注入密钥(配置化 seam)。
 * 还承载"全局加解密开关"(开关关 → 明文直通,便于联调),对标真实工程的配置中心开关。
 */
public class CryptoConfig {

    private final boolean encryptSwitchOn; // 来自配置中心;false = 明文直通
    private final CryptoPrimitives primitives;

    public CryptoConfig(boolean encryptSwitchOn) { this(encryptSwitchOn, null); }

    public CryptoConfig(boolean encryptSwitchOn, CryptoPrimitives primitives) {
        this.encryptSwitchOn = encryptSwitchOn;
        this.primitives = primitives;
    }

    public boolean isEncryptOn() { return encryptSwitchOn; }

    /** 按地区档案 + 交易标识挑一个 provider(Envelope / StaticSm4Ecb / ...)。 */
    public CryptoProvider resolve(RegionProfile region, String txCode) {
        if (primitives == null) {
            throw new IllegalStateException("加密开关开启时必须注入 CryptoPrimitives");
        }
        String scheme = region.cryptoScheme(txCode);
        if ("ENVELOPE_SM2_SM4".equals(scheme)) {
            return new EnvelopeCryptoProvider(
                    primitives,
                    required(region.getPeerPublicKey(), "peerPublicKey"),
                    required(region.getSelfPrivateKey(), "selfPrivateKey"));
        }
        if ("STATIC_SM4_ECB".equals(scheme)) {
            return new StaticSm4EcbCryptoProvider(
                    primitives, required(region.getStaticSm4Key(), "staticSm4Key"));
        }
        throw new IllegalArgumentException("交易 " + txCode + " 未配置可用的加解密方案: " + scheme);
    }

    private String required(String value, String name) {
        if (value == null || value.trim().isEmpty()) {
            throw new IllegalStateException("加密开关开启时必须从 RegionProfile 注入 " + name);
        }
        return value;
    }
}
