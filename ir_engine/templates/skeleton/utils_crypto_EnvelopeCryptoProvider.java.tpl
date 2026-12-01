package ${package};

/** SM2 传一次性会话密钥、对称算法加密载荷的数字信封方案，无签名。 */
public class EnvelopeCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "ENVELOPE_SM2_SM4";

    private final CryptoPrimitives primitives;
    private final String algorithm;
    private final String mode;
    private final String peerPublicKey;
    private final String selfPrivateKey;
    private final String ivHex;
    private final boolean randomIv;

    public EnvelopeCryptoProvider(
            CryptoPrimitives primitives, String algorithm, String mode,
            String peerPublicKey, String selfPrivateKey,
            String ivHex, boolean randomIv) {
        this.primitives = primitives;
        this.algorithm = algorithm;
        this.mode = mode;
        this.peerPublicKey = peerPublicKey;
        this.selfPrivateKey = selfPrivateKey;
        this.ivHex = ivHex;
        this.randomIv = randomIv;
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        String sessionKey = primitives.sm2Decrypt(secret, selfPrivateKey);
        return payload(sessionKey).decrypt(secret, iv, body);
    }

    @Override
    public CipherResult encrypt(String plain) {
        String sessionKey = primitives.generateSessionKey(sessionKeyBytes());
        CipherResult cipher = payload(sessionKey).encrypt(plain);
        return new CipherResult(
                primitives.sm2Encrypt(sessionKey, peerPublicKey),
                cipher.getMessage(), cipher.getIv(), cipher.getTag());
    }

    @Override
    public String scheme() { return SCHEME; }

    /** 载荷加解密复用对称方案实现，保证 IV/模式处理与 SYMMETRIC 一致。 */
    private SymmetricCryptoProvider payload(String sessionKey) {
        return new SymmetricCryptoProvider(
                primitives, algorithm, mode, sessionKey, ivHex, randomIv);
    }

    private int sessionKeyBytes() {
        if ("AES".equalsIgnoreCase(algorithm)) {
            return 32;
        }
        return "DESede".equalsIgnoreCase(algorithm) || "TRIPLE_DES".equalsIgnoreCase(algorithm)
                ? 24 : 16;
    }
}
