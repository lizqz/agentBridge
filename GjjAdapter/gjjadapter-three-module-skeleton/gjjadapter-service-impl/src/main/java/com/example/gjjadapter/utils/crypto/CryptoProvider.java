package com.example.gjjadapter.utils.crypto;

/** 可插拔加解密方案，不承载密钥来源。 */
public interface CryptoProvider {
    String decrypt(String secret, String body);
    CipherResult encrypt(String plain);
    String scheme();
}
