package com.example.gjjadapter.utils;

/** JSON/XML 报文与 DTO 的双向编解码接口。 */
public interface MessageCodec {
    <T> T decode(String text, Class<T> type);
    String encode(Object value);
    String format();
}
