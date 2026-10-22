package com.example.adapter.crypto;

/**
 * 数字信封方案:SM2 传对称密钥、SM4 扛业务载荷,每报文一次性会话密钥,无签名。
 * 对标真实工程的"回单类"加解密。算法结构保留,密钥来源与库实现留空。
 */
public class EnvelopeCryptoProvider implements CryptoProvider {

    private final CryptoPrimitives primitives;
    private final String peerPublicKey;   // 对端(下游)公钥,来自 RegionProfile,勿硬编码
    private final String selfPrivateKey;  // 本方私钥,来自密钥管理,勿硬编码

    public EnvelopeCryptoProvider(CryptoPrimitives primitives, String peerPublicKey, String selfPrivateKey) {
        this.primitives = primitives;
        this.peerPublicKey = peerPublicKey;
        this.selfPrivateKey = selfPrivateKey;
    }

    @Override
    public String decrypt(String secret, String body) {
        // 结构:K = sm2Decrypt(secret, 本方私钥) → plain = sm4Decrypt(body, K)
        String sessionKey = primitives.sm2Decrypt(secret, selfPrivateKey);
        return primitives.sm4Decrypt(body, sessionKey);
    }

    @Override
    public CipherResult encrypt(String plain) {
        // 结构:K = generateSessionKey(16) → secret = sm2Encrypt(K, 对端公钥) → message = sm4Encrypt(plain, K)
        String sessionKey = primitives.generateSessionKey(16);
        String secret = primitives.sm2Encrypt(sessionKey, peerPublicKey);
        String message = primitives.sm4Encrypt(plain, sessionKey);
        return new CipherResult(secret, message);
    }

    /**
     * 使用请求中的数字信封密钥加密响应 DATA。
     * ZJSZ001 响应没有 LSMY 字段，因此响应不能携带新生成的会话密钥。
     */
    public CipherResult encryptWithRequestSecret(String requestSecret, String plain) {
        String sessionKey = primitives.sm2Decrypt(requestSecret, selfPrivateKey);
        return new CipherResult(null, primitives.sm4Encrypt(plain, sessionKey));
    }

    @Override
    public String scheme() { return "ENVELOPE_SM2_SM4"; }
}
