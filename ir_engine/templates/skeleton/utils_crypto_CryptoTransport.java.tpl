package ${package};

import ${base_package}.config.RegionProfile;

/**
 * 传输层唯一的加解密边界：HTTP 与 SOCKET 都从这里进出，控制器/网关不再自行解密。
 *
 * <p>明文只存在于边界内部；secret 与 iv 由各协议头透传，ECB 或 NONE 场景为 null。
 */
public class CryptoTransport {
    /** 数字信封会话密钥的协议头名。 */
    public static final String SECRET_HEADER = "X-Crypto-Secret";
    /** 随机 IV 的协议头名；仅 ivPolicy=RANDOM_PER_MESSAGE 时使用。 */
    public static final String IV_HEADER = "X-Crypto-Iv";

    private final CryptoConfig cryptoConfig;
    private final RegionProfile profile;

    public CryptoTransport(CryptoConfig cryptoConfig, RegionProfile profile) {
        this.cryptoConfig = cryptoConfig;
        this.profile = profile;
    }

    /** 该交易是否需要加解密；关闭开关或方案为 NONE 时直通。 */
    public boolean enabled(String transactionCode) {
        if (!cryptoConfig.isEncryptOn(profile)) {
            return false;
        }
        return !isNone(profile.cryptoScheme(transactionCode));
    }

    /** 整报文解密；未启用时原样返回，业务层始终处理明文。 */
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
