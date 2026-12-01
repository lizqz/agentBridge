package ${package};

/** SM4-ECB 静态密钥方案；算法细节由 CryptoPrimitives 实现。 */
public class StaticSm4EcbCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "STATIC_SM4_ECB";

    private final CryptoPrimitives primitives;
    private final String staticKey;

    public StaticSm4EcbCryptoProvider(CryptoPrimitives primitives, String staticKey) {
        this.primitives = primitives;
        this.staticKey = staticKey;
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        return primitives.sm4Decrypt(body, staticKey, "ECB", null);
    }

    @Override
    public CipherResult encrypt(String plain) {
        return new CipherResult(null, primitives.sm4Encrypt(plain, staticKey, "ECB", null));
    }

    @Override
    public String scheme() { return SCHEME; }
}
