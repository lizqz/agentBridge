package com.example.gjjadapter.utils.crypto;

/** SM2 传一次性会话密钥、SM4 加密载荷的数字信封方案，无签名。 */
public class EnvelopeCryptoProvider implements CryptoProvider {
    public static final String SCHEME = "ENVELOPE_SM2_SM4";

    private final CryptoPrimitives primitives;
    private final String peerPublicKey;
    private final String selfPrivateKey;

    public EnvelopeCryptoProvider(
            CryptoPrimitives primitives, String peerPublicKey, String selfPrivateKey) {
        this.primitives = primitives;
        this.peerPublicKey = peerPublicKey;
        this.selfPrivateKey = selfPrivateKey;
    }

    @Override
    public String decrypt(String secret, String body) {
        String sessionKey = primitives.sm2Decrypt(secret, selfPrivateKey);
        return primitives.sm4Decrypt(body, sessionKey);
    }

    @Override
    public CipherResult encrypt(String plain) {
        String sessionKey = primitives.generateSessionKey(16);
        return new CipherResult(
                primitives.sm2Encrypt(sessionKey, peerPublicKey),
                primitives.sm4Encrypt(plain, sessionKey));
    }

    @Override
    public String scheme() { return SCHEME; }
}
