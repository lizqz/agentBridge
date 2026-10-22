package com.example.gjjadapter.utils.crypto;

import com.example.gjjadapter.config.RegionProfile;
import com.example.gjjadapter.utils.CommonUtil;

/** 全局开关、按地区/交易选 Provider，以及密钥注入的唯一装配点。 */
public class CryptoConfig {
    private final boolean globalSwitchOn;
    private final CryptoPrimitives primitives;

    public CryptoConfig(boolean globalSwitchOn, CryptoPrimitives primitives) {
        this.globalSwitchOn = globalSwitchOn;
        this.primitives = primitives;
    }

    public boolean isEncryptOn(RegionProfile profile) {
        return globalSwitchOn && profile.isEncryptionEnabled();
    }

    public CryptoProvider resolve(RegionProfile profile, String transactionCode) {
        if (primitives == null) {
            throw new IllegalStateException("加密开启时必须注入 CryptoPrimitives");
        }
        String scheme = profile.cryptoScheme(transactionCode);
        if (EnvelopeCryptoProvider.SCHEME.equals(scheme)) {
            return new EnvelopeCryptoProvider(
                    primitives,
                    required(profile.getPeerPublicKey(), "peerPublicKey"),
                    required(profile.getSelfPrivateKey(), "selfPrivateKey"));
        }
        if (StaticSm4EcbCryptoProvider.SCHEME.equals(scheme)) {
            return new StaticSm4EcbCryptoProvider(
                    primitives, required(profile.getStaticSm4Key(), "staticSm4Key"));
        }
        throw new IllegalArgumentException("交易未配置加解密方案: " + transactionCode);
    }

    private String required(String value, String name) {
        if (CommonUtil.isBlank(value)) {
            throw new IllegalStateException("RegionProfile 缺少 " + name);
        }
        return value;
    }
}
