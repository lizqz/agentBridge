package com.example.gjjadapter.utils;

/** JSON Codec 占位；接入行内批准的 JSON 库后填写。 */
public class JsonMessageCodec implements MessageCodec {
    @Override
    public <T> T decode(String text, Class<T> type) {
        throw new UnsupportedOperationException("TODO(接入): JSON String -> DTO");
    }

    @Override
    public String encode(Object value) {
        throw new UnsupportedOperationException("TODO(接入): DTO -> JSON String");
    }

    @Override
    public String format() { return "JSON"; }
}
