package com.example.gjjadapter.utils;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/** 按 RegionProfile 的报文格式选择 JSON/XML Codec。 */
public class MessageCodecRegistry {
    private final Map<String, MessageCodec> codecs = new LinkedHashMap<>();

    public MessageCodecRegistry register(MessageCodec codec) {
        if (codec == null || CommonUtil.isBlank(codec.format())) {
            throw new IllegalArgumentException("Codec 和 format 不能为空");
        }
        codecs.put(normalize(codec.format()), codec);
        return this;
    }

    public MessageCodec resolve(String format) {
        MessageCodec codec = codecs.get(normalize(format));
        if (codec == null) {
            throw new IllegalArgumentException("未注册报文格式: " + format);
        }
        return codec;
    }

    private String normalize(String format) {
        return format == null ? "" : format.trim().toUpperCase(Locale.ROOT);
    }
}
