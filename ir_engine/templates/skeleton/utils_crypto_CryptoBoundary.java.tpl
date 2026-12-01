package ${package};

import ${base_package}.config.RegionProfile;

/** 协议边界加解密门面：Controller/Socket 只调用这里，业务层始终处理明文。 */
public class CryptoBoundary {
    private final CryptoConfig cryptoConfig;
    private final RegionProfile profile;

    public CryptoBoundary(CryptoConfig cryptoConfig, RegionProfile profile) {
        this.cryptoConfig = cryptoConfig;
        this.profile = profile;
    }

    public boolean enabled(String transactionCode) {
        if (!cryptoConfig.isEncryptOn(profile)) {
            return false;
        }
        return !isNone(profile.cryptoScheme(transactionCode));
    }

    /** 整报文解密；iv 由协议头透传（ECB 或 NONE 场景为 null）。 */
    public String decrypt(String transactionCode, String secret, String iv, String body) {
        if (!enabled(transactionCode)) {
            return body;
        }
        return cryptoConfig.resolve(profile, transactionCode).decrypt(secret, iv, body);
    }

    /** 整报文加密；返回的 CipherResult 携带 secret 与本次使用的 IV。 */
    public CipherResult encrypt(String transactionCode, String plain) {
        if (!enabled(transactionCode)) {
            return new CipherResult(null, plain);
        }
        return cryptoConfig.resolve(profile, transactionCode).encrypt(plain);
    }

    private boolean isNone(String scheme) {
        return scheme == null || scheme.isEmpty() || "NONE".equalsIgnoreCase(scheme);
    }
}
