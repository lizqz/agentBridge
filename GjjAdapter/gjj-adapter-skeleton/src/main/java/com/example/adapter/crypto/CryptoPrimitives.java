package com.example.adapter.crypto;

/**
 * 国密原语封装(对标真实工程的 EncryptUtil,底层可用 hutool 等实现)。
 * 结构保留、实现留空 —— 按目标中心的库版本填充(注意不同中心国密库小版本可能不兼容)。
 */
public interface CryptoPrimitives {
    String sm2Encrypt(String text, String publicKey);   // 用对端公钥加密会话密钥
    String sm2Decrypt(String cipher, String privateKey);// 用本方私钥解出会话密钥
    String sm4Encrypt(String text, String key);         // ECB / CBC 由实现决定;密钥须 16 字节
    String sm4Decrypt(String cipher, String key);
    String generateSessionKey(int len);                 // 一次性会话密钥(如 16 位随机 ASCII)
}
