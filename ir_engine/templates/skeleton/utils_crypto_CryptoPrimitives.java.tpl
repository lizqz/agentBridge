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

    /**
     * 原始字节（HEX）SM4 加解密：用于国标测试向量与二进制字段。
     *
     * <p>文本接口按 UTF-8 编码，无法表达 0x00 等任意字节，因此单独保留 HEX 入口。
     */
    default String sm4EncryptHex(String plainHex, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 SM4 HEX 加密");
    }

    default String sm4DecryptHex(String cipherHex, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 SM4 HEX 解密");
    }

    default String aesEncryptHex(String plainHex, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 AES HEX 加密");
    }

    default String aesDecryptHex(String cipherHex, String key, String mode, String iv) {
        throw new UnsupportedOperationException("未实现 AES HEX 解密");
    }

    /**
     * 按算法名分派对称加密：SM4/AES/DESede。
     *
     * <p>未知算法直接抛异常，不再默默回落到 SM4——否则 IR 写错算法时只有等到
     * 对接方解密失败才暴露。
     */
    default String symmetricEncrypt(
            String algorithm, String plain, String key, String mode, String iv) {
        if ("AES".equalsIgnoreCase(algorithm)) {
            return aesEncrypt(plain, key, mode, iv);
        }
        if ("DESede".equalsIgnoreCase(algorithm) || "TRIPLE_DES".equalsIgnoreCase(algorithm)) {
            return desEdeEncrypt(plain, key, mode, iv);
        }
        if ("SM4".equalsIgnoreCase(algorithm)) {
            return sm4Encrypt(plain, key, mode, iv);
        }
        throw new UnsupportedOperationException("未实现的载荷算法: " + algorithm);
    }

    default String symmetricDecrypt(
            String algorithm, String cipher, String key, String mode, String iv) {
        if ("AES".equalsIgnoreCase(algorithm)) {
            return aesDecrypt(cipher, key, mode, iv);
        }
        if ("DESede".equalsIgnoreCase(algorithm) || "TRIPLE_DES".equalsIgnoreCase(algorithm)) {
            return desEdeDecrypt(cipher, key, mode, iv);
        }
        if ("SM4".equalsIgnoreCase(algorithm)) {
            return sm4Decrypt(cipher, key, mode, iv);
        }
        throw new UnsupportedOperationException("未实现的载荷算法: " + algorithm);
    }

    /** SM3 摘要，返回 HEX。 */
    default String sm3Hash(String text) {
        throw new UnsupportedOperationException("未实现 SM3 摘要");
    }
}
