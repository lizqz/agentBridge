package ${package};

/** 静态对称方案（AES/SM4/3DES）通用 Provider；算法细节由 CryptoPrimitives 实现。 */
public class SymmetricCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "SYMMETRIC";

    private final CryptoPrimitives primitives;
    private final String algorithm;
    private final String mode;
    private final String keyHex;
    private final String ivHex;
    private final boolean randomIv;

    public SymmetricCryptoProvider(
            CryptoPrimitives primitives, String algorithm, String mode,
            String keyHex, String ivHex, boolean randomIv) {
        this.primitives = primitives;
        this.algorithm = algorithm;
        this.mode = mode;
        this.keyHex = keyHex;
        this.ivHex = ivHex;
        this.randomIv = randomIv;
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        return dispatch(false, body, effectiveIv(iv));
    }

    @Override
    public CipherResult encrypt(String plain) {
        String iv = freshIv();
        return new CipherResult(null, dispatch(true, plain, iv), iv, null);
    }

    @Override
    public String scheme() {
        return SCHEME;
    }

    /** ECB 不使用 IV；静态策略只认配置 IV，随机策略必须由请求头带入 IV。 */
    private String effectiveIv(String fromRequest) {
        if ("ECB".equalsIgnoreCase(mode)) {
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

    private String freshIv() {
        if ("ECB".equalsIgnoreCase(mode)) {
            return null;
        }
        return randomIv ? primitives.generateSessionKey(ivLength()) : ivHex;
    }

    private int ivLength() {
        if ("GCM".equalsIgnoreCase(mode)) {
            return 12;
        }
        return "DESede".equalsIgnoreCase(algorithm) ? 8 : 16;
    }

    private String dispatch(boolean encrypt, String text, String iv) {
        if ("AES".equalsIgnoreCase(algorithm)) {
            return encrypt
                    ? primitives.aesEncrypt(text, keyHex, mode, iv)
                    : primitives.aesDecrypt(text, keyHex, mode, iv);
        }
        if ("DESede".equalsIgnoreCase(algorithm) || "TRIPLE_DES".equalsIgnoreCase(algorithm)) {
            return encrypt
                    ? primitives.desEdeEncrypt(text, keyHex, mode, iv)
                    : primitives.desEdeDecrypt(text, keyHex, mode, iv);
        }
        return encrypt
                ? primitives.sm4Encrypt(text, keyHex, mode, iv)
                : primitives.sm4Decrypt(text, keyHex, mode, iv);
    }
}
