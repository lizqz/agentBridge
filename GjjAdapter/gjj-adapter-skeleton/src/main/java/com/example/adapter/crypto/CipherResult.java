package com.example.adapter.crypto;

/** 加密结果:密文体 + 加密后的会话密钥(数字信封方案用)。对标真实工程的 {secret, message}。 */
public class CipherResult {
    private String secret;   // 加密后的会话密钥(信封方案回 header);静态密钥方案可为 null
    private String message;  // 密文业务体(回 body)

    public CipherResult() {}
    public CipherResult(String secret, String message) { this.secret = secret; this.message = message; }
    public String getSecret() { return secret; }
    public void setSecret(String secret) { this.secret = secret; }
    public String getMessage() { return message; }
    public void setMessage(String message) { this.message = message; }
}
