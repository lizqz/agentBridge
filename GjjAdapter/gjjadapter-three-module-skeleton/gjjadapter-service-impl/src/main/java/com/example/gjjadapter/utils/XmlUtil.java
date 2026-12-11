package com.example.gjjadapter.utils;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.dataformat.xml.XmlMapper;

/**
 * XML 序列化工具（基于 Jackson XML，与 XmlDataPacketCodec 同一技术栈）。
 *
 * <p>根元素 / 字段名由 DTO 上的 {@code @JacksonXmlRootElement}、
 * {@code @JacksonXmlProperty} 按文档原名声明，这里只负责序列化。
 *
 * <p>提供两种空标签策略：
 * <ul>
 *   <li>模式一（默认）：无属性、无值（{@code null}）的空标签不输出；空串 {@code ""} 视为有值，照常输出。</li>
 *   <li>模式二：无属性、无值的标签也输出为空元素 {@code <field/>}。</li>
 * </ul>
 */
public final class XmlUtil {

    /** 模式一：值为 null 的无属性空标签不输出（空串 "" 仍序列化）。 */
    private static final XmlMapper OMIT_EMPTY = buildMapper(JsonInclude.Include.NON_NULL);
    /** 模式二：值为 null 的无属性标签也输出为空元素 &lt;field/&gt;。 */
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
     * 模式一：值为 null 的空标签不序列化；空串 "" 视为有值，照常输出。
     * 保持原方法签名兼容。
     */
    public static String toXml(Object value, String charset) {
        return toXml(value, charset, false);
    }

    /**
     * 两种模式统一入口。
     *
     * @param includeEmptyTags false=null 空标签不输出（模式一）；true=null 空标签也输出（模式二）
     */
    public static String toXml(Object value, String charset, boolean includeEmptyTags) {
        XmlMapper mapper = includeEmptyTags ? KEEP_EMPTY : OMIT_EMPTY;
        return decorate(mapper, value, charset);
    }

    /** 直接返回按 charset 编码后的字节（真正决定 GBK / UTF-8 落字节的地方）。 */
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
            // 去掉 Jackson 可能自带的 XML 声明，按目标 charset 重写声明，保证声明与实际落字节编码一致。
            int declEnd = xml.indexOf("?>");
            if (xml.startsWith("<?xml") && declEnd > 0) {
                xml = xml.substring(declEnd + 2).trim();
            }
            return "<?xml version=\"1.0\" encoding=\"" + normalizeCharset(charset) + "\"?>" + xml;
        } catch (Exception error) {
            throw new IllegalArgumentException("对象序列化为 XML 失败: " + error.getMessage(), error);
        }
    }

    private static String normalizeCharset(String charset) {
        return (charset == null || charset.trim().isEmpty()) ? "UTF-8" : charset.trim();
    }
}
