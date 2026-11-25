package ${package};

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** JSON Codec 占位；当前 XML 入口不会调用。接入时替换为行内批准的 JSON 库。 */
public class JsonMessageCodec implements MessageCodec {
    private static final Pattern TRANSACTION_CODE = Pattern.compile(
            "\"(?:TxCode|JYDM)\"\\s*:\\s*\"([^\"]+)\"");

    @Override
    public <T> T decode(String text, Class<T> type) {
        throw new UnsupportedOperationException("TODO(接入): JSON String -> DTO");
    }

    @Override
    public String encode(Object value, String transactionCode) {
        throw new UnsupportedOperationException("TODO(接入): DTO -> JSON String");
    }

    @Override
    public String transactionCode(String text) {
        Matcher matcher = TRANSACTION_CODE.matcher(text == null ? "" : text);
        return matcher.find() ? matcher.group(1) : "";
    }

    @Override
    public String format() {
        return "JSON";
    }
}