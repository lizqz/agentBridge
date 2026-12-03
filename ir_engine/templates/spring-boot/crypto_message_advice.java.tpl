package ${package};

import ${base_package}.utils.crypto.CipherResult;
import ${base_package}.utils.crypto.CryptoTransport;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Type;
import java.nio.charset.StandardCharsets;
import org.springframework.core.MethodParameter;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpInputMessage;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServerHttpResponse;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.RequestBodyAdvice;
import org.springframework.web.servlet.mvc.method.annotation.ResponseBodyAdvice;

/**
 * HTTP 传输层加解密切面：请求体读入前解密、响应体写出前加密。
 *
 * <p>控制器只处理明文；与 SOCKET 网关共享同一个 {@link CryptoTransport}，
 * 传输层不再各自维护一套解密实现。交易码取自入口类的 TRANSACTION_CODE 常量。
 */
@ControllerAdvice
public class CryptoMessageAdvice implements RequestBodyAdvice, ResponseBodyAdvice<Object> {
    private final CryptoTransport cryptoTransport;

    public CryptoMessageAdvice(CryptoTransport cryptoTransport) {
        this.cryptoTransport = cryptoTransport;
    }

    @Override
    public boolean supports(MethodParameter methodParameter, Type targetType,
            Class<? extends HttpMessageConverter<?>> converterType) {
        return true;
    }

    @Override
    public HttpInputMessage beforeBodyRead(HttpInputMessage inputMessage,
            MethodParameter parameter, Type targetType,
            Class<? extends HttpMessageConverter<?>> converterType) throws IOException {
        String transactionCode = transactionCode(parameter.getContainingClass());
        if (!cryptoTransport.enabled(transactionCode)) {
            return inputMessage;
        }
        String secret = header(inputMessage.getHeaders(), CryptoTransport.SECRET_HEADER);
        String iv = header(inputMessage.getHeaders(), CryptoTransport.IV_HEADER);
        String cipherText = new String(
                readAll(inputMessage.getBody()), StandardCharsets.UTF_8);
        String plain = cryptoTransport.decrypt(transactionCode, secret, iv, cipherText);
        return new PlainInputMessage(
                inputMessage.getHeaders(), plain.getBytes(StandardCharsets.UTF_8));
    }

    @Override
    public Object afterBodyRead(Object body, HttpInputMessage inputMessage,
            MethodParameter parameter, Type targetType,
            Class<? extends HttpMessageConverter<?>> converterType) {
        return body;
    }

    @Override
    public Object handleEmptyBody(Object body, HttpInputMessage inputMessage,
            MethodParameter parameter, Type targetType,
            Class<? extends HttpMessageConverter<?>> converterType) {
        return body;
    }

    @Override
    public boolean supports(MethodParameter returnType,
            Class<? extends HttpMessageConverter<?>> converterType) {
        return true;
    }

    @Override
    public Object beforeBodyWrite(Object body, MethodParameter returnType,
            MediaType selectedContentType,
            Class<? extends HttpMessageConverter<?>> selectedConverterType,
            ServerHttpRequest request, ServerHttpResponse response) {
        if (!(body instanceof String)) {
            return body;
        }
        String transactionCode = transactionCode(returnType.getContainingClass());
        if (!cryptoTransport.enabled(transactionCode)) {
            return body;
        }
        CipherResult cipher = cryptoTransport.encrypt(transactionCode, (String) body);
        if (cipher.getSecret() != null && !cipher.getSecret().isEmpty()) {
            response.getHeaders().set(CryptoTransport.SECRET_HEADER, cipher.getSecret());
        }
        if (cipher.getIv() != null && !cipher.getIv().isEmpty()) {
            response.getHeaders().set(CryptoTransport.IV_HEADER, cipher.getIv());
        }
        return cipher.getMessage();
    }

    /** 交易码由入口常量提供：加解密在控制器之前/之后执行，拿不到方法参数。 */
    private static String transactionCode(Class<?> controller) {
        try {
            Object value = controller.getField("TRANSACTION_CODE").get(null);
            return value == null ? "" : value.toString();
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException(
                    "入口缺少 TRANSACTION_CODE 常量: " + controller.getName(), error);
        }
    }

    private static String header(HttpHeaders headers, String name) {
        String value = headers.getFirst(name);
        return value == null ? "" : value;
    }

    private static byte[] readAll(InputStream stream) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int read;
        while ((read = stream.read(chunk)) != -1) {
            buffer.write(chunk, 0, read);
        }
        return buffer.toByteArray();
    }

    /** 解密后的请求体：headers 保持原样，body 换成明文。 */
    private static final class PlainInputMessage implements HttpInputMessage {
        private final HttpHeaders headers;
        private final byte[] body;

        private PlainInputMessage(HttpHeaders headers, byte[] body) {
            this.headers = headers;
            this.body = body;
        }

        @Override
        public InputStream getBody() {
            return new ByteArrayInputStream(body);
        }

        @Override
        public HttpHeaders getHeaders() {
            return headers;
        }
    }
}
