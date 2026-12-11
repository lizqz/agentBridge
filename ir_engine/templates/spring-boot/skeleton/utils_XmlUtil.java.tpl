package ${package};

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.dataformat.xml.XmlMapper;

/**
 * XML 序列化工具（基于 Jackson XML，与 XmlDataPacketCodec 同一技术栈）。
 *
 * <p>根元素与字段名由 DTO 上的 {@code @JacksonXmlRootElement} /
 * {@code @JacksonXmlProperty} 按文档原名声明，这里只负责序列化。
 *
 * <p>两种空标签策略：
 * <ul>
 *   <li>模式一（默认）：无属性、值为 {@code null} 的标签不输出；
 *       空串 {@code ""} 视为有值，照常输出。</li>
 *   <li>模式二：无属性、值为 {@code null} 的标签也输出为空元素。</li>
 * </ul>
 */
public final class XmlUtil {

    /** 模式一：值为 null 的空标签不输出（空串仍序列化）。 */
    private static final XmlMapper OMIT_EMPTY = buildMapper(JsonInclude.Include.NON_NULL);
    /** 模式二：值为 null 的标签也输出为空元素。 */
    private static final XmlMapper KEEP_EMPTY = buildMapper(JsonInclude.Include.ALWAYS);

    private XmlUtil() {
    }

    private static XmlMapper buildMapper(JsonInclude.Include inclusion) {
        XmlMapper mapper = new XmlMapper();
        mapper.configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);
        mapper.setSerializationInclusion(inclusion);
        return mapper;
    }

    /**
     * 模式一：null 空标签不序列化；空串 "" 视为有值，照常输出。
     */
    public static String toXml(Object value, String charset) {
        return toXml(value, charset, false);
    }

    /**
     * 两种模式统一入口。
     *
     * @param includeEmptyTags false=null 空标签不输出；true=也输出空标签
     */
    public static String toXml(Object value, String charset, boolean includeEmptyTags) {
        XmlMapper mapper = includeEmptyTags ? KEEP_EMPTY : OMIT_EMPTY;
        return decorate(mapper, value, charset);
    }

    /** 返回按 charset 编码后的字节（真正决定 GBK/UTF-8 落字节）。 */
    public static byte[] toXmlBytes(Object value, String charset, boolean includeEmptyTags) {
        String xml = toXml(value, charset, includeEmptyTags);
        try {
            return xml.getBytes(normalizeCharset(charset));
        } catch (Exception error) {
            throw new IllegalArgumentException("XML 编码失败: " + error.getMessage(), error);
        }
    }

    private static String decorate(XmlMapper mapper, Object value, String charset) {
        try {
            String xml = mapper.writeValueAsString(value).trim();
            // 去掉可能自带的声明，按目标 charset 重写，保证声明与落字节编码一致。
            int declEnd = xml.indexOf("?>");
            if (xml.startsWith("<?xml") && declEnd > 0) {
                xml = xml.substring(declEnd + 2).trim();
            }
            String declared = "<?xml version=\"1.0\" encoding=\"" + normalizeCharset(charset) + "\"?>";
            return declared + xml;
        } catch (Exception error) {
            throw new IllegalArgumentException("对象序列化为 XML 失败: " + error.getMessage(), error);
        }
    }

    private static String normalizeCharset(String charset) {
        return (charset == null || charset.trim().isEmpty()) ? "UTF-8" : charset.trim();
    }
}