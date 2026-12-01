package ${package};

/** NONE 方案的空实现：解密/加密原样直通，避免把“不加密”误判为异常。 */
public final class NoopCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "NONE";
    public static final NoopCryptoProvider INSTANCE = new NoopCryptoProvider();

    private NoopCryptoProvider() {
    }

    @Override
    public String decrypt(String secret, String iv, String body) {
        return body;
    }

    @Override
    public CipherResult encrypt(String plain) {
        return new CipherResult(null, plain);
    }

    @Override
    public String scheme() {
        return SCHEME;
    }
}
