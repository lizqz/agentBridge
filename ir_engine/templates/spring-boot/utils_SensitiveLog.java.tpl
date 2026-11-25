package ${package};

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.regex.Pattern;

/** 入出参日志渲染：敏感字段脱敏并限制单条日志长度。 */
public final class SensitiveLog {
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final Pattern SENSITIVE = Pattern.compile(
            "\"(password|passwd|pwd|token|accessToken|secret|privateKey|userKey|ciphertext|encryptedPayload)\""
                    + "\\s*:\\s*\"(?:\\\\.|[^\"\\\\])*\"",
            Pattern.CASE_INSENSITIVE);
    private static final int MAX_CHARS = 4096;

    private SensitiveLog() {
    }

    public static String json(Object value) {
        if (value == null) {
            return "null";
        }
        try {
            String text = MAPPER.writeValueAsString(value);
            text = SENSITIVE.matcher(text).replaceAll("\"$$1\":\"***\"");
            if (text.length() > MAX_CHARS) {
                return text.substring(0, MAX_CHARS) + "...(truncated)";
            }
            return text;
        } catch (Exception error) {
            return value.getClass().getSimpleName();
        }
    }
}