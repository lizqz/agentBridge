package com.example.gjjadapter.utils.crypto;

/** 加密结果：可选密钥密文和业务密文。 */
public class CipherResult {
    private String secret;
    private String message;

    public CipherResult() {
    }

    public CipherResult(String secret, String message) {
        this.secret = secret;
        this.message = message;
    }

    public String getSecret() { return secret; }
    public void setSecret(String secret) { this.secret = secret; }
    public String getMessage() { return message; }
    public void setMessage(String message) { this.message = message; }
}
