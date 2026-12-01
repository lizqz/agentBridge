package ${package};

/** 标准密码学原语抽象：国密 + 标准对称/摘要，实现见 GeneratedCryptoPrimitives。 */
public interface CryptoPrimitives {
    String sm2Encrypt(String plain, String publicKey);

    String sm2Decrypt(String cipher, String privateKey);

    /** SM4 加密；mode 为 ECB/CBC/GCM/CFB，iv 为 HEX（ECB 可空）。 */
    String sm4Encrypt(String plain, String key, String mode, String iv);

    String sm4Decrypt(String cipher, String key, String mode, String iv);

    /** 生成指定字节数的随机 HEX 串；用于会话密钥与随机 IV。 */
    String generateSessionKey(int byteLength);

    /** AES 加密；mode 为 ECB/CBC/GCM，iv 为 HEX（ECB 可空）。默认实现抛异常以兼容旧实现。 */
    default String aesEncrypt(String plain, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 AES 加密");
    }

    default String aesDecrypt(String cipher, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 AES 解密");
    }

    /** 3DES(DESede) 加密；mode 为 ECB/CBC，iv 为 HEX（ECB 可空）。 */
    default String desEdeEncrypt(String plain, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 3DES 加密");
    }

    default String desEdeDecrypt(String cipher, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 3DES 解密");
    }

    /** SM3 摘要，返回 HEX。 */
    default String sm3Hash(String text) {
        throw new UnsupportedOperationException("未实现 SM3 摘要");
    }
}
