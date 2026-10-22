package com.example.gjjadapter.utils;

/** XML Codec 占位；接入时同时明确 UTF-8/GBK。 */
public class XmlMessageCodec implements MessageCodec {
    @Override
    public <T> T decode(String text, Class<T> type) {
        throw new UnsupportedOperationException("TODO(接入): XML String -> DTO");
    }

    @Override
    public String encode(Object value) {
        throw new UnsupportedOperationException("TODO(接入): DTO -> XML String");
    }

    @Override
    public String format() { return "XML"; }
}
