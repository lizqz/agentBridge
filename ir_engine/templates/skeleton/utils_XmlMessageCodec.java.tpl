package ${package};

import java.io.ByteArrayInputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Modifier;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

/**
 * 纯 JDK XML 编解码器：按字段名（忽略大小写、下划线和中划线）映射简单 DTO。
 * 复杂嵌套/集合字段由接入方按报文契约扩展。
 */
public class XmlMessageCodec implements MessageCodec {
    @Override
    public <T> T decode(String text, Class<T> type) {
        try {
            Document document = parse(text);
            T target = type.getDeclaredConstructor().newInstance();
            populate(target, document.getDocumentElement());
            return target;
        } catch (Exception error) {
            throw new IllegalArgumentException(
                    "XML 解码失败: " + error.getMessage(), error);
        }
    }

    @Override
    public String encode(Object value) {
        StringBuilder builder = new StringBuilder("<body>");
        append(builder, value);
        builder.append("</body>");
        return builder.toString();
    }

    @Override
    public String transactionCode(String text) {
        try {
            String code = findText(parse(text).getDocumentElement(), "JYDM");
            return code == null ? "" : code;
        } catch (Exception error) {
            return "";
        }
    }

    @Override
    public String format() {
        return "XML";
    }

    private Document parse(String text) throws Exception {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(false);
        factory.setExpandEntityReferences(false);
        try {
            factory.setFeature(
                    "http://apache.org/xml/features/disallow-doctype-decl", true);
        } catch (Exception ignored) {
            // 老版本解析器不支持该特性时保持默认安全设置。
        }
        return factory.newDocumentBuilder().parse(
                new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)));
    }

    private void populate(Object target, Element element) {
        NodeList children = element.getChildNodes();
        for (int index = 0; index < children.getLength(); index++) {
            Node node = children.item(index);
            if (!(node instanceof Element)) {
                continue;
            }
            Element child = (Element) node;
            Field field = findField(target.getClass(), child.getNodeName());
            if (field != null) {
                Object value = convert(child.getTextContent(), field.getType());
                if (value != null) {
                    try {
                        field.setAccessible(true);
                        field.set(target, value);
                    } catch (Exception ignored) {
                        // 复杂字段留给接入方扩展。
                    }
                }
            }
            populate(target, child);
        }
    }

    private Field findField(Class<?> type, String name) {
        String normalized = normalize(name);
        for (Class<?> current = type;
                current != null && current != Object.class;
                current = current.getSuperclass()) {
            for (Field field : current.getDeclaredFields()) {
                if (Modifier.isStatic(field.getModifiers())) {
                    continue;
                }
                if (normalize(field.getName()).equals(normalized)) {
                    return field;
                }
            }
        }
        return null;
    }

    private String normalize(String value) {
        return value == null ? "" : value.replace("_", "")
                .replace("-", "").toLowerCase(Locale.ROOT);
    }

    private Object convert(String text, Class<?> type) {
        String value = text == null ? "" : text.trim();
        if (type == String.class) {
            return text;
        }
        if (type == Integer.class || type == int.class) {
            return value.isEmpty() ? null : Integer.valueOf(value);
        }
        if (type == Long.class || type == long.class) {
            return value.isEmpty() ? null : Long.valueOf(value);
        }
        if (type == BigDecimal.class) {
            return value.isEmpty() ? null : new BigDecimal(value);
        }
        if (type == Boolean.class || type == boolean.class) {
            return value.isEmpty() ? null : Boolean.valueOf(value);
        }
        return null;
    }

    private void append(StringBuilder builder, Object value) {
        for (Class<?> current = value.getClass();
                current != null && current != Object.class;
                current = current.getSuperclass()) {
            for (Field field : current.getDeclaredFields()) {
                if (Modifier.isStatic(field.getModifiers())) {
                    continue;
                }
                try {
                    field.setAccessible(true);
                    Object item = field.get(value);
                    if (item instanceof String || item instanceof Number
                            || item instanceof Boolean || item instanceof Character) {
                        builder.append('<').append(field.getName()).append('>')
                                .append(escape(String.valueOf(item)))
                                .append("</").append(field.getName()).append('>');
                    }
                } catch (Exception ignored) {
                    // 复杂字段留给接入方扩展。
                }
            }
        }
    }

    private String findText(Element element, String name) {
        if (element.getNodeName().equalsIgnoreCase(name)) {
            return element.getTextContent().trim();
        }
        NodeList children = element.getChildNodes();
        for (int index = 0; index < children.getLength(); index++) {
            Node node = children.item(index);
            if (node instanceof Element) {
                String found = findText((Element) node, name);
                if (found != null) {
                    return found;
                }
            }
        }
        return null;
    }

    private String escape(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\"", "&quot;");
    }
}