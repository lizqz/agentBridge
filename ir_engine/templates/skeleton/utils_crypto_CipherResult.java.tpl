package ${package};

/** 加密结果：可选密钥密文、业务密文，以及 CBC/GCM 需要的 IV 与认证标签。 */
public class CipherResult {
    private String secret;
    private String message;
    private String iv;
    private String tag;

    public CipherResult() {
    }

    public CipherResult(String secret, String message) {
        this.secret = secret;
        this.message = message;
    }

    public CipherResult(String secret, String message, String iv, String tag) {
        this.secret = secret;
        this.message = message;
        this.iv = iv;
        this.tag = tag;
    }

    public String getSecret() { return secret; }
    public void setSecret(String secret) { this.secret = secret; }
    public String getMessage() { return message; }
    public void setMessage(String message) { this.message = message; }
    public String getIv() { return iv; }
    public void setIv(String iv) { this.iv = iv; }
    public String getTag() { return tag; }
    public void setTag(String tag) { this.tag = tag; }
}
