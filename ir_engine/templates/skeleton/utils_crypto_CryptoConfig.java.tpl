package ${package};

import ${base_package}.config.RegionProfile;
import ${base_package}.utils.CommonUtil;

/** 按地区/交易选 Provider，以及密钥注入的唯一装配点；开关只认 RegionProfile。 */
public class CryptoConfig {
    private final CryptoPrimitives primitives;

    public CryptoConfig(CryptoPrimitives primitives) {
        this.primitives = primitives;
    }

    public boolean isEncryptOn(RegionProfile profile) {
        return profile.isEncryptionEnabled();
    }

    public CryptoProvider resolve(RegionProfile profile, String transactionCode) {
        String scheme = profile.cryptoScheme(transactionCode);
        String family = familyOf(scheme);
        if ("NONE".equals(family)) {
            return NoopCryptoProvider.INSTANCE;
        }
        if (primitives == null) {
            throw new IllegalStateException("加密开启时必须注入 CryptoPrimitives");
        }
        String algorithm = payloadAlgorithm(profile.cryptoAlgorithm(transactionCode));
        String mode = defaultMode(profile.cryptoMode(transactionCode));
        boolean randomIv = isRandomIv(profile, transactionCode);
        String staticIv = staticIv(profile, mode, randomIv);
        if ("ENVELOPE".equals(family)) {
            // 信封方案的载荷密钥来自每条报文的会话密钥，基础 suite 不绑定静态密钥。
            CipherSuite suite = new CipherSuite(
                    family, algorithm, mode, "", staticIv, randomIv);
            return new EnvelopeCryptoProvider(
                    primitives, suite,
                    required(profile.getPeerPublicKey(), "peerPublicKey"),
                    required(profile.getSelfPrivateKey(), "selfPrivateKey"));
        }
        if ("STATIC_SM4_ECB".equals(family)) {
            return new StaticSm4EcbCryptoProvider(primitives, new CipherSuite(
                    family, "SM4", "ECB",
                    required(profile.getStaticSm4Key(), "staticSm4Key"), null, false));
        }
        if ("SYMMETRIC".equals(family)) {
            return new SymmetricCryptoProvider(primitives, new CipherSuite(
                    family, algorithm, mode,
                    required(keyFor(profile, algorithm), "keyFor(" + algorithm + ")"),
                    staticIv, randomIv));
        }
        throw new IllegalArgumentException("交易未配置解密方案: " + transactionCode);
    }

    /** 方案族归一化：旧 ENVELOPE_SM2_SM4 归入 ENVELOPE，STATIC_SM4_ECB 保持独立。 */
    private String familyOf(String scheme) {
        if (CommonUtil.isBlank(scheme)) {
            return "NONE";
        }
        String upper = scheme.toUpperCase();
        if ("NONE".equals(upper)) {
            return "NONE";
        }
        if ("ENVELOPE_SM2_SM4".equals(upper) || "ENVELOPE".equals(upper)) {
            return "ENVELOPE";
        }
        if ("STATIC_SM4_ECB".equals(upper)) {
            return "STATIC_SM4_ECB";
        }
        if ("SYMMETRIC".equals(upper)) {
            return "SYMMETRIC";
        }
        throw new IllegalArgumentException("未知加解密方案: " + scheme);
    }

    /** IR 的 TRIPLE_DES 归一为 JCE 算法名 DESede；缺省（NONE/空）按 SM4。 */
    private String payloadAlgorithm(String algorithm) {
        if (CommonUtil.isBlank(algorithm) || "NONE".equalsIgnoreCase(algorithm)) {
            return "SM4";
        }
        if ("TRIPLE_DES".equalsIgnoreCase(algorithm) || "DESEDE".equalsIgnoreCase(algorithm)) {
            return "DESede";
        }
        if ("AES".equalsIgnoreCase(algorithm) || "SM4".equalsIgnoreCase(algorithm)) {
            return algorithm.toUpperCase();
        }
        throw new IllegalArgumentException("不支持的载荷算法: " + algorithm);
    }

    private String keyFor(RegionProfile profile, String algorithm) {
        if ("AES".equalsIgnoreCase(algorithm)) {
            return profile.getAesKey();
        }
        if ("DESede".equalsIgnoreCase(algorithm)) {
            return profile.getDesEdeKey();
        }
        return profile.getStaticSm4Key();
    }

    /** ECB 与随机 IV 策略都不使用配置 IV；静态策略必须配置，缺失即失败。 */
    private String staticIv(RegionProfile profile, String mode, boolean randomIv) {
        if ("ECB".equalsIgnoreCase(mode) || randomIv) {
            return null;
        }
        return required(profile.getCryptoIv(), "cryptoIv");
    }

    private boolean isRandomIv(RegionProfile profile, String transactionCode) {
        return "RANDOM_PER_MESSAGE".equalsIgnoreCase(profile.cryptoIvPolicy(transactionCode));
    }

    private String defaultMode(String mode) {
        return CommonUtil.isBlank(mode) || "NONE".equalsIgnoreCase(mode) ? "ECB" : mode;
    }

    private String required(String value, String name) {
        if (CommonUtil.isBlank(value)) {
            throw new IllegalStateException("RegionProfile 缺少 " + name);
        }
        return value;
    }
}
