package ${package};

/** SM2 传一次性会话密钥、对称算法加密载荷的数字信封方案，无签名。 */
public class EnvelopeCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "ENVELOPE_SM2_SM4";

    private final CryptoPrimitives primitives;
    private final CipherSuite suite;
    private final String peerPublicKey;
    private final String selfPrivateKey;

    public EnvelopeCryptoProvider(
            CryptoPrimitives primitives, CipherSuite suite,
            String peerPublicKey, String selfPrivateKey) {
        this.primitives = primitives;
        this.suite = suite;
        this.peerPublicKey = peerPublicKey;
        this.selfPrivateKey = selfPrivateKey;
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        String sessionKey = primitives.sm2Decrypt(secret, selfPrivateKey);
        return new SymmetricCryptoProvider(primitives, suite.withKey(sessionKey))
                .decrypt(secret, iv, body);
    }

    @Override
    public CipherResult encrypt(String plain) {
        String sessionKey = primitives.generateSessionKey(suite.sessionKeyBytes());
        CipherResult cipher = new SymmetricCryptoProvider(
                primitives, suite.withKey(sessionKey)).encrypt(plain);
        return new CipherResult(
                primitives.sm2Encrypt(sessionKey, peerPublicKey),
                cipher.getMessage(), cipher.getIv(), cipher.getTag());
    }

    @Override
    public String scheme() { return SCHEME; }
}
