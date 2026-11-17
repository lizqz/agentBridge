package ${package};

/** JSON/XML 报文与 DTO 的双向编解码接口。 */
public interface MessageCodec {
    <T> T decode(String text, Class<T> type);

    String encode(Object value);

    /** 从完整报文中提取交易码字段（例如 XML 的 JYDM）。 */
    String transactionCode(String text);

    String format();
}