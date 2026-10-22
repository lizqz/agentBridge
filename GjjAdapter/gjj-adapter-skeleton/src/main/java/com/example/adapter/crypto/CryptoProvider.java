package com.example.adapter.crypto;

/**
 * 加解密提供者:一个地区/一类交易一套实现。可插拔多方案(数字信封 / 静态 ECB / ...)。
 * 适配 seam —— 每对接一个新中心,通常只需选/配一个 provider,不改上层。
 */
public interface CryptoProvider {
    /** 入向:解密请求。secret=加密会话密钥(信封方案在请求头,静态方案可忽略),body=密文体。返回明文。 */
    String decrypt(String secret, String body);
    /** 出向:加密响应。plain=明文体。返回 {secret, message};静态方案 secret 可为 null。 */
    CipherResult encrypt(String plain);
    /** 本 provider 的方案标识,便于 CryptoConfig 按交易/地区选择。 */
    String scheme();
}
