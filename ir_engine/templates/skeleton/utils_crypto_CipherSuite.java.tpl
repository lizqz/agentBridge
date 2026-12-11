package ${package};

/**
 * 单个交易的加解密参数值对象：方案、算法、模式、密钥与 IV 策略整体传递。
 *
 * <p>构造后不可变；数字信封换用会话密钥时通过 {@link #withKey(String)} 派生新实例，
 * 避免各 Provider 再维护一套算法/模式字段。
 */
public final class CipherSuite {
    private final String scheme;
    private final String algorithm;
    private final String mode;
    private final String keyHex;
    private final String ivHex;
    private final boolean randomIv;

    public CipherSuite(
            String scheme, String algorithm, String mode,
            String keyHex, String ivHex, boolean randomIv) {
        if (algorithm == null || algorithm.isEmpty()) {
            throw new IllegalArgumentException("载荷算法不能为空");
        }
        if (mode == null || mode.isEmpty()) {
            throw new IllegalArgumentException("加密模式不能为空");
        }
        this.scheme = scheme;
        this.algorithm = algorithm;
        this.mode = mode;
        this.keyHex = keyHex;
        this.ivHex = ivHex;
        this.randomIv = randomIv;
    }

    /** 换用本次会话密钥，其余参数保持不变。 */
    public CipherSuite withKey(String key) {
        return new CipherSuite(scheme, algorithm, mode, key, ivHex, randomIv);
    }

    public String getScheme() { return scheme; }
    public String getAlgorithm() { return algorithm; }
    public String getMode() { return mode; }
    public String getKeyHex() { return keyHex; }
    public String getIvHex() { return ivHex; }
    public boolean isRandomIv() { return randomIv; }

    /** ECB 不使用 IV；其它模式必须提供 IV。 */
    public boolean usesIv() {
        return !"ECB".equalsIgnoreCase(mode);
    }

    /** 解密侧 IV：静态策略取配置值，随机策略必须由请求带入。 */
    public String effectiveIv(String fromRequest) {
        if (!usesIv()) {
            return null;
        }
        if (!randomIv) {
            return ivHex;
        }
        if (fromRequest == null || fromRequest.isEmpty()) {
            throw new IllegalStateException(mode + " 模式使用随机 IV，请求缺少 IV");
        }
        return fromRequest;
    }

    /** 加密侧 IV：ECB 为 null，随机策略每次生成，静态策略取配置值。 */
    public String freshIv(CryptoPrimitives primitives) {
        if (!usesIv()) {
            return null;
        }
        return randomIv ? primitives.generateSessionKey(ivLength()) : ivHex;
    }

    public int ivLength() {
        if ("GCM".equalsIgnoreCase(mode)) {
            return 12;
        }
        return "DESede".equalsIgnoreCase(algorithm) ? 8 : 16;
    }

    /** 会话密钥字节数：AES-256 / 3DES-192 / SM4-128。 */
    public int sessionKeyBytes() {
        if ("AES".equalsIgnoreCase(algorithm)) {
            return 32;
        }
        if ("DESede".equalsIgnoreCase(algorithm)
                || "TRIPLE_DES".equalsIgnoreCase(algorithm)) {
            return 24;
        }
        return 16;
    }
}
