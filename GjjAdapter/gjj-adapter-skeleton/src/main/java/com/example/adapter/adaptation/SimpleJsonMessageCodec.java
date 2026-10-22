package com.example.adapter.adaptation;

import java.lang.reflect.Field;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 不依赖界面或框架的 UTF-8 扁平 JSON 编解码器。 */
public class SimpleJsonMessageCodec implements MessageCodec {
    @Override
    public <T> T decode(String text, Class<T> type) {
        Object parsed = new Parser(text).parseValue();
        if (!(parsed instanceof Map)) {
            throw new IllegalArgumentException("JSON 顶层必须是对象");
        }
        if (Map.class.isAssignableFrom(type)) {
            return type.cast(parsed);
        }
        try {
            T target = type.getDeclaredConstructor().newInstance();
            Map<?, ?> values = (Map<?, ?>) parsed;
            for (Field field : fields(type)) {
                if (!values.containsKey(field.getName())) {
                    continue;
                }
                field.setAccessible(true);
                field.set(target, convert(values.get(field.getName()), field.getType()));
            }
            return target;
        } catch (ReflectiveOperationException e) {
            throw new IllegalArgumentException("无法反序列化 " + type.getName(), e);
        }
    }

    @Override
    public String encode(Object dto) {
        StringBuilder out = new StringBuilder();
        writeValue(out, dto);
        return out.toString();
    }

    private Object convert(Object value, Class<?> targetType) {
        if (value == null || targetType.isInstance(value)) {
            return value;
        }
        if (targetType == String.class) {
            return String.valueOf(value);
        }
        if (targetType == BigDecimal.class) {
            return new BigDecimal(String.valueOf(value));
        }
        if (targetType == Integer.class || targetType == int.class) {
            return Integer.valueOf(String.valueOf(value));
        }
        if (targetType == Long.class || targetType == long.class) {
            return Long.valueOf(String.valueOf(value));
        }
        if (targetType == Boolean.class || targetType == boolean.class) {
            return Boolean.valueOf(String.valueOf(value));
        }
        throw new IllegalArgumentException("不支持的 JSON 字段类型: " + targetType.getName());
    }

    private void writeValue(StringBuilder out, Object value) {
        if (value == null) {
            out.append("null");
        } else if (value instanceof String || value instanceof Character) {
            writeString(out, String.valueOf(value));
        } else if (value instanceof Number || value instanceof Boolean) {
            out.append(value);
        } else if (value instanceof Map) {
            writeMap(out, (Map<?, ?>) value);
        } else if (value instanceof Collection) {
            out.append('[');
            boolean first = true;
            for (Object item : (Collection<?>) value) {
                if (!first) out.append(',');
                writeValue(out, item);
                first = false;
            }
            out.append(']');
        } else {
            Map<String, Object> values = new LinkedHashMap<>();
            try {
                for (Field field : fields(value.getClass())) {
                    field.setAccessible(true);
                    values.put(field.getName(), field.get(value));
                }
            } catch (IllegalAccessException e) {
                throw new IllegalArgumentException("无法序列化 " + value.getClass().getName(), e);
            }
            writeMap(out, values);
        }
    }

    private void writeMap(StringBuilder out, Map<?, ?> values) {
        out.append('{');
        boolean first = true;
        for (Map.Entry<?, ?> entry : values.entrySet()) {
            if (!first) out.append(',');
            writeString(out, String.valueOf(entry.getKey()));
            out.append(':');
            writeValue(out, entry.getValue());
            first = false;
        }
        out.append('}');
    }

    private void writeString(StringBuilder out, String value) {
        out.append('"');
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            switch (ch) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\b': out.append("\\b"); break;
                case '\f': out.append("\\f"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (ch < 0x20) out.append(String.format("\\u%04x", (int) ch));
                    else out.append(ch);
            }
        }
        out.append('"');
    }

    private List<Field> fields(Class<?> type) {
        List<Field> result = new ArrayList<>();
        Class<?> current = type;
        while (current != null && current != Object.class) {
            for (Field field : current.getDeclaredFields()) {
                if (!java.lang.reflect.Modifier.isStatic(field.getModifiers())) {
                    result.add(field);
                }
            }
            current = current.getSuperclass();
        }
        return result;
    }

    private static final class Parser {
        private final String text;
        private int position;

        private Parser(String text) { this.text = text == null ? "" : text; }

        private Object parseValue() {
            skipWhitespace();
            if (position >= text.length()) throw error("空 JSON");
            char ch = text.charAt(position);
            if (ch == '{') return parseObject();
            if (ch == '[') return parseArray();
            if (ch == '"') return parseString();
            if (text.startsWith("true", position)) { position += 4; return true; }
            if (text.startsWith("false", position)) { position += 5; return false; }
            if (text.startsWith("null", position)) { position += 4; return null; }
            return parseNumber();
        }

        private Map<String, Object> parseObject() {
            Map<String, Object> values = new LinkedHashMap<>();
            expect('{');
            skipWhitespace();
            if (peek('}')) { position++; return values; }
            while (true) {
                skipWhitespace();
                String key = parseString();
                skipWhitespace();
                expect(':');
                values.put(key, parseValue());
                skipWhitespace();
                if (peek('}')) { position++; return values; }
                expect(',');
            }
        }

        private List<Object> parseArray() {
            List<Object> values = new ArrayList<>();
            expect('[');
            skipWhitespace();
            if (peek(']')) { position++; return values; }
            while (true) {
                values.add(parseValue());
                skipWhitespace();
                if (peek(']')) { position++; return values; }
                expect(',');
            }
        }

        private String parseString() {
            expect('"');
            StringBuilder value = new StringBuilder();
            while (position < text.length()) {
                char ch = text.charAt(position++);
                if (ch == '"') return value.toString();
                if (ch != '\\') { value.append(ch); continue; }
                if (position >= text.length()) throw error("字符串转义不完整");
                char escaped = text.charAt(position++);
                switch (escaped) {
                    case '"': value.append('"'); break;
                    case '\\': value.append('\\'); break;
                    case '/': value.append('/'); break;
                    case 'b': value.append('\b'); break;
                    case 'f': value.append('\f'); break;
                    case 'n': value.append('\n'); break;
                    case 'r': value.append('\r'); break;
                    case 't': value.append('\t'); break;
                    case 'u':
                        if (position + 4 > text.length()) throw error("Unicode 转义不完整");
                        value.append((char) Integer.parseInt(text.substring(position, position + 4), 16));
                        position += 4;
                        break;
                    default: throw error("不支持的转义字符 " + escaped);
                }
            }
            throw error("字符串未结束");
        }

        private BigDecimal parseNumber() {
            int start = position;
            while (position < text.length()) {
                char ch = text.charAt(position);
                if ((ch >= '0' && ch <= '9') || ch == '-' || ch == '+' || ch == '.' || ch == 'e' || ch == 'E') {
                    position++;
                } else break;
            }
            if (start == position) throw error("无法解析 JSON 值");
            return new BigDecimal(text.substring(start, position));
        }

        private void skipWhitespace() {
            while (position < text.length() && Character.isWhitespace(text.charAt(position))) position++;
        }
        private boolean peek(char expected) { return position < text.length() && text.charAt(position) == expected; }
        private void expect(char expected) {
            skipWhitespace();
            if (!peek(expected)) throw error("期望 '" + expected + "'");
            position++;
        }
        private IllegalArgumentException error(String message) {
            return new IllegalArgumentException(message + ", position=" + position);
        }
    }
}
