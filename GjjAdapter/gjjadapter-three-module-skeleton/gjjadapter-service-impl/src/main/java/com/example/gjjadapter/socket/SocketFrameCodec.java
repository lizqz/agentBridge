package com.example.gjjadapter.socket;

import java.nio.ByteBuffer;
import java.nio.charset.Charset;

/** 四字节长度头加报文体的中性 Socket 帧编解码器。 */
public class SocketFrameCodec {
    private static final int HEADER_LENGTH = 4;

    public byte[] encode(String message, String charsetName) {
        byte[] payload = message.getBytes(Charset.forName(charsetName));
        ByteBuffer frame = ByteBuffer.allocate(HEADER_LENGTH + payload.length);
        frame.putInt(payload.length);
        frame.put(payload);
        return frame.array();
    }

    public String decode(byte[] frame, String charsetName) {
        if (frame == null || frame.length < HEADER_LENGTH) {
            throw new IllegalArgumentException("Socket 帧长度不足");
        }
        ByteBuffer buffer = ByteBuffer.wrap(frame);
        int payloadLength = buffer.getInt();
        if (payloadLength < 0 || payloadLength != buffer.remaining()) {
            throw new IllegalArgumentException("Socket 帧长度头不匹配");
        }
        byte[] payload = new byte[payloadLength];
        buffer.get(payload);
        return new String(payload, Charset.forName(charsetName));
    }
}
