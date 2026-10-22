package com.example.adapter.adaptation;

/**
 * 报文编解码 —— 明文 String <-> DTO(XML / JSON)。对标真实工程的 XMLUtil / 通用解析工具。
 * 适配 seam:报文格式(XML/JSON)、编码(UTF-8/GBK)随地区变。
 */
public interface MessageCodec {
    <T> T decode(String text, Class<T> type);
    String encode(Object dto);
}
