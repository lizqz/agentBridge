package com.example.adapter.crypto;

/**
 * 静态密钥方案:SM4-ECB + 配置静态密钥,仅入向解密(比信封方案简单一档)。
 * 对标真实工程的"查询类"加解密。展示"同一工程多套加解密并存"。
 */
public class StaticSm4EcbCryptoProvider implements CryptoProvider {

    private final CryptoPrimitives primitives;
    private final String staticKey; // 来自 RegionProfile,勿硬编码

    public StaticSm4EcbCryptoProvider(CryptoPrimitives primitives, String staticKey) {
        this.primitives = primitives;
        this.staticKey = staticKey;
    }

    @Override
    public String decrypt(String secret, String body) {
        // 结构:plain = sm4Decrypt(body, staticKey)  (ECB, 忽略 secret)
        return primitives.sm4Decrypt(body, staticKey);
    }

    @Override
    public CipherResult encrypt(String plain) {
        return new CipherResult(null, primitives.sm4Encrypt(plain, staticKey));
    }

    @Override
    public String scheme() { return "STATIC_SM4_ECB"; }
}
