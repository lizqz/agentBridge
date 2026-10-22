package com.example.gjjadapter.utils.crypto;

/** 国密原语抽象；实现按目标中心批准的库版本填充。 */
public interface CryptoPrimitives {
    String sm2Encrypt(String plain, String publicKey);
    String sm2Decrypt(String cipher, String privateKey);
    String sm4Encrypt(String plain, String key);
    String sm4Decrypt(String cipher, String key);
    String generateSessionKey(int byteLength);
}
