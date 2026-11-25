package ${package};

import java.io.StringReader;
import java.lang.reflect.Field;
import java.lang.reflect.Modifier;
import java.math.BigDecimal;
import java.util.Locale;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;
import org.xml.sax.InputSource;

/**
 * 纯 JDK XML 编解码器：按 {@code <field name="...">} 属性映射 DTO，
 * 输出 {@code <message><head>...<body>...</body></message>} 结构。字符集由调用方的
 * {@code StringReader} 处理，避免 XML 声明与字节编码二次转换冲突。
 */
public class XmlMessageCodec implements MessageCodec {
    private static final String FIELD = "field";
    private static final String FIELD_LIST = "field-list";
    private static final String NAME_ATTRIBUTE = "name";
    private static final String TRANSACTION_CODE_FIELD = "TxCode";

    @Override
    public <T> T decode(String text, Class<T> type) {
        try {
            Document document = parse(text);
            T target = type.getDeclaredConstructor().newInstance();
            Element body = findChild(document.getDocumentElement(), "body");
            populate(target, body == null ? document.getDocumentElement() : body);
            return target;
        } catch (Exception error) {
            throw new IllegalArgumentException(
                    "XML 解码失败: " + error.getMessage(), error);
        }
    }

    @Override
    public String encode(Object value, String transactionCode) {
        StringBuilder builder = new StringBuilder("<message><head>");
        appendField(builder, TRANSACTION_CODE_FIELD,
                transactionCode == null ? "" : transactionCode);
        builder.append("</head><body>");
        append(builder, value);
        builder.append("</body></message>");
        return builder.toString();
    }

    @Override
    public String transactionCode(String text) {
        try {
            Document document = parse(text);
            Element head = findChild(document.getDocumentElement(), "head");
            String code = fieldValue(
                    head == null ? document.getDocumentElement() : head,
                    TRANSACTION_CODE_FIELD);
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
                new InputSource(new StringReader(text == null ? "" : text)));
    }

    private void populate(Object target, Element parent) {
        NodeList children = parent.getChildNodes();
        for (int index = 0; index < children.getLength(); index++) {
            Node node = children.item(index);
            if (!(node instanceof Element)) {
                continue;
            }
            Element child = (Element) node;
            if (FIELD.equals(child.getNodeName())) {
                String name = child.getAttribute(NAME_ATTRIBUTE);
                Field field = findField(target.getClass(), name);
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
            } else {
                populate(target, child);
            }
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
                        appendField(builder, field.getName(), String.valueOf(item));
                    }
                } catch (Exception ignored) {
                    // 复杂字段留给接入方扩展。
                }
            }
        }
    }

    private void appendField(StringBuilder builder, String name, String value) {
        builder.append('<').append(FIELD).append(' ')
                .append(NAME_ATTRIBUTE).append("=\"")
                .append(escape(name)).append("\">")
                .append(escape(value))
                .append("</").append(FIELD).append('>');
    }

    private Element findChild(Element parent, String name) {
        if (parent == null) {
            return null;
        }
        NodeList children = parent.getChildNodes();
        for (int index = 0; index < children.getLength(); index++) {
            Node node = children.item(index);
            if (node instanceof Element && name.equals(node.getNodeName())) {
                return (Element) node;
            }
        }
        return null;
    }

    private String fieldValue(Element parent, String name) {
        if (parent == null) {
            return null;
        }
        NodeList children = parent.getChildNodes();
        for (int index = 0; index < children.getLength(); index++) {
            Node node = children.item(index);
            if (!(node instanceof Element)) {
                continue;
            }
            Element child = (Element) node;
            if (FIELD.equals(child.getNodeName())
                    && name.equalsIgnoreCase(child.getAttribute(NAME_ATTRIBUTE))) {
                return child.getTextContent().trim();
            }
        }
        return null;
    }

    private String escape(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\"", "&quot;");
    }
}