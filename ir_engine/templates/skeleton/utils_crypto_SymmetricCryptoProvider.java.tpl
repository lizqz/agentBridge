package ${package};

/** 静态对称方案（AES/SM4/3DES）通用 Provider；算法参数由 CipherSuite 值对象承载。 */
public class SymmetricCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "SYMMETRIC";

    private final CryptoPrimitives primitives;
    private final CipherSuite suite;

    public SymmetricCryptoProvider(CryptoPrimitives primitives, CipherSuite suite) {
        this.primitives = primitives;
        this.suite = suite;
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        return primitives.symmetricDecrypt(
                suite.getAlgorithm(), body, suite.getKeyHex(),
                suite.getMode(), suite.effectiveIv(iv));
    }

    @Override
    public CipherResult encrypt(String plain) {
        String iv = suite.freshIv(primitives);
        return new CipherResult(
                null,
                primitives.symmetricEncrypt(
                        suite.getAlgorithm(), plain, suite.getKeyHex(),
                        suite.getMode(), iv),
                iv,
                null);
    }

    @Override
    public String scheme() {
        return SCHEME;
    }
}
