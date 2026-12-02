package ${package};

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.dataformat.xml.XmlMapper;

/**
 * 纯数据包 XML 编解码器。
 *
 * <p>适用于接口文档只定义业务数据包、没有公共报文头/报文体的协议：报文本身就是
 * {@code <AccountOpenApplyInfo><ReqCode>...</ReqCode></AccountOpenApplyInfo>}，
 * 交易码由帧头或路由提供。根元素与元素名由 DTO 上的
 * {@code @JacksonXmlRootElement}/{@code @JacksonXmlProperty} 按文档原名声明，
 * 这里只负责序列化与反序列化，不额外包装 {@code <message><head><body>} 结构。
 */
public class XmlDataPacketCodec implements MessageCodec {
    private final XmlMapper mapper;

    public XmlDataPacketCodec() {
        mapper = new XmlMapper();
        mapper.configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);
        // 文档样例只携带实际使用的字段，未赋值字段不输出空元素。
        mapper.setSerializationInclusion(JsonInclude.Include.NON_NULL);
    }

    @Override
    public <T> T decode(String text, Class<T> type) {
        try {
            return mapper.readValue(text == null ? "" : text, type);
        } catch (Exception error) {
            throw new IllegalArgumentException(
                    "XML 数据包解码失败: " + error.getMessage(), error);
        }
    }

    @Override
    public String encode(Object value, String transactionCode) {
        try {
            String xml = mapper.writeValueAsString(value);
            int declaration = xml.indexOf("?>");
            // 数据包报文不带 XML 声明，报文长度按数据包本身计算。
            return declaration >= 0 ? xml.substring(declaration + 2).trim() : xml.trim();
        } catch (Exception error) {
            throw new IllegalArgumentException(
                    "XML 数据包编码失败: " + error.getMessage(), error);
        }
    }

    @Override
    public String transactionCode(String text) {
        // 数据包没有公共报文头，交易码由帧头或路由提供。
        return "";
    }

    @Override
    public String format() {
        return "XML";
    }
}
