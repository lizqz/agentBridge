package ${package};

import ${base_package}.in.${request_class};
import ${base_package}.impl.${interact_class};
import ${base_package}.out.${response_class};
import ${base_package}.utils.MessageCodec;
import ${base_package}.utils.${codec_class};
import ${base_package}.utils.crypto.CipherResult;
import ${base_package}.utils.crypto.CryptoBoundary;
import javax.servlet.http.HttpServletResponse;
import org.springframework.web.bind.annotation.RequestHeader;
${extra_imports}

/** ${api_method} 控制器 —— 原始报文入口：边界解密/加密后转内部 DTO。 */
${class_annotations}
public class ${entry_class} {
    /** 交易码常量，用于路由识别与自动化测试定位。 */
    public static final String TRANSACTION_CODE = ${transaction_code};
    /** 通讯元数据快照（入口路径、方法、内容类型等）。 */
    public static final String COMMUNICATION = ${communication_json};
    /** 信封密钥（secret）的 HTTP 头名。 */
    public static final String SECRET_HEADER = "X-Crypto-Secret";
    /** 随机 IV 的 HTTP 头名；仅 ivPolicy=RANDOM_PER_MESSAGE 时使用。 */
    public static final String IV_HEADER = "X-Crypto-Iv";

    private final ${interact_class} interact;
    private final CryptoBoundary cryptoBoundary;
    private final MessageCodec codec = new ${codec_class}();

    public ${entry_class}(${interact_class} interact, CryptoBoundary cryptoBoundary) {
        this.interact = interact;
        this.cryptoBoundary = cryptoBoundary;
    }

${method_annotations}
    public String ${api_method}(
            @RequestBody String rawBody,
            @RequestHeader(value = SECRET_HEADER, required = false) String secret,
            @RequestHeader(value = IV_HEADER, required = false) String iv,
            HttpServletResponse response) {
        String plain = cryptoBoundary.decrypt(TRANSACTION_CODE, secret, iv, rawBody);
        ${request_class} request = codec.decode(plain, ${request_class}.class);
        ${response_class} result = interact.${api_method}(request);
        CipherResult cipher = cryptoBoundary.encrypt(
                TRANSACTION_CODE, codec.encode(result, TRANSACTION_CODE));
        if (cipher.getSecret() != null && !cipher.getSecret().isEmpty()) {
            response.setHeader(SECRET_HEADER, cipher.getSecret());
        }
        if (cipher.getIv() != null && !cipher.getIv().isEmpty()) {
            response.setHeader(IV_HEADER, cipher.getIv());
        }
        return cipher.getMessage();
    }
}