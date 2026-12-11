package ${package};

/** SM4-ECB 静态密钥方案；算法参数由 CipherSuite 值对象承载。 */
public class StaticSm4EcbCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "STATIC_SM4_ECB";

    private final CryptoPrimitives primitives;
    private final CipherSuite suite;

    public StaticSm4EcbCryptoProvider(CryptoPrimitives primitives, CipherSuite suite) {
        this.primitives = primitives;
        this.suite = suite;
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        return primitives.symmetricDecrypt(
                suite.getAlgorithm(), body, suite.getKeyHex(),
                suite.getMode(), null);
    }

    @Override
    public CipherResult encrypt(String plain) {
        return new CipherResult(
                null,
                primitives.symmetricEncrypt(
                        suite.getAlgorithm(), plain, suite.getKeyHex(),
                        suite.getMode(), null));
    }

    @Override
    public String scheme() { return SCHEME; }
}
