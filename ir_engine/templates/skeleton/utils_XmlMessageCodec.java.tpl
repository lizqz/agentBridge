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
 * 输出 {@code <message><head>...<body>...</body></message>} 结构。
 *
 * <p>报文头字段声明在 {@code BaseRequest}/{@code BaseResponse} 里，编解码时写入
 * {@code head} 节点；交易自身的报文体字段写入 {@code body} 节点。文档没有公共报文头时
 * 基类为空，报文结构与旧版本保持一致。字符集由调用方的 {@code StringReader} 处理，
 * 避免 XML 声明与字节编码二次转换冲突。
 */
public class XmlMessageCodec implements MessageCodec {
    private static final String ROOT_ELEMENT = "${envelope_root}";
    private static final String HEAD_ELEMENT = "${envelope_head}";
    private static final String BODY_ELEMENT = "${envelope_body}";
    private static final String FIELD = "${envelope_field}";
    private static final String FIELD_LIST = "${envelope_list}";
    private static final String NAME_ATTRIBUTE = "${envelope_name_attribute}";
    private static final String TRANSACTION_CODE_FIELD = "${envelope_transaction_code}";

    @Override
    public <T> T decode(String text, Class<T> type) {
        try {
            Document document = parse(text);
            T target = type.getDeclaredConstructor().newInstance();
            Element root = document.getDocumentElement();
            Element head = findChild(root, HEAD_ELEMENT);
            Element body = findChild(root, BODY_ELEMENT);
            if (head == null && body == null) {
                populate(target, root);
            } else {
                populate(target, head);
                populate(target, body);
            }
            return target;
        } catch (Exception error) {
            throw new IllegalArgumentException(
                    "XML 解码失败: " + error.getMessage(), error);
        }
    }

    @Override
    public String encode(Object value, String transactionCode) {
        StringBuilder builder = new StringBuilder();
        builder.append('<').append(ROOT_ELEMENT).append('>');
        builder.append('<').append(HEAD_ELEMENT).append('>');
        boolean codeWritten = appendInherited(builder, value);
        if (!codeWritten) {
            appendField(builder, TRANSACTION_CODE_FIELD,
                    transactionCode == null ? "" : transactionCode);
        }
        builder.append("</").append(HEAD_ELEMENT).append('>');
        builder.append('<').append(BODY_ELEMENT).append('>');
        appendOwn(builder, value);
        builder.append("</").append(BODY_ELEMENT).append('>');
        builder.append("</").append(ROOT_ELEMENT).append('>');
        return builder.toString();
    }

    @Override
    public String transactionCode(String text) {
        try {
            Document document = parse(text);
            Element head = findChild(document.getDocumentElement(), HEAD_ELEMENT);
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
        if (parent == null) {
            return;
        }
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

    /**
     * 把父类（公共报文头基类）声明的字段写入 head 节点。
     *
     * @return 是否已经写过交易码字段，避免重复写两次
     */
    private boolean appendInherited(StringBuilder builder, Object value) {
        boolean codeWritten = false;
        for (Class<?> current = value.getClass().getSuperclass();
                current != null && current != Object.class;
                current = current.getSuperclass()) {
            for (Field field : current.getDeclaredFields()) {
                if (Modifier.isStatic(field.getModifiers())) {
                    continue;
                }
                try {
                    field.setAccessible(true);
                    Object item = field.get(value);
                    if (!isScalar(item)) {
                        continue;
                    }
                    appendField(builder, field.getName(), String.valueOf(item));
                    if (normalize(field.getName())
                            .equals(normalize(TRANSACTION_CODE_FIELD))) {
                        codeWritten = true;
                    }
                } catch (Exception ignored) {
                    // 复杂字段留给接入方扩展。
                }
            }
        }
        return codeWritten;
    }

    /** 把 DTO 自身声明的报文体字段写入 body 节点。 */
    private void appendOwn(StringBuilder builder, Object value) {
        for (Field field : value.getClass().getDeclaredFields()) {
            if (Modifier.isStatic(field.getModifiers())) {
                continue;
            }
            try {
                field.setAccessible(true);
                Object item = field.get(value);
                if (isScalar(item)) {
                    appendField(builder, field.getName(), String.valueOf(item));
                }
            } catch (Exception ignored) {
                // 复杂字段留给接入方扩展。
            }
        }
    }

    private boolean isScalar(Object item) {
        return item instanceof String || item instanceof Number
                || item instanceof Boolean || item instanceof Character;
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
