package ${package};

/** 可插拔加解密方案，不承载密钥来源；iv 由协议边界透传，ECB 场景为 null。 */
public interface CryptoProvider {
    String decrypt(String secret, String iv, String body);
    CipherResult encrypt(String plain);
    String scheme();
}
