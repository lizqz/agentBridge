package ${package};

import java.nio.charset.Charset;

/**
 * 长度头加报文体的中性 Socket 帧编解码器。
 * HEADER_LENGTH 来自 IR 的 socket.fixedLengthBytes / lengthHeaderBytes。
 */
public class SocketFrameCodec {
    public static final int HEADER_LENGTH = ${fixed_length_bytes};

    public byte[] encode(String message, String charsetName) {
        byte[] payload = message.getBytes(Charset.forName(charsetName));
        byte[] frame = new byte[HEADER_LENGTH + payload.length];
        long length = payload.length;
        for (int index = HEADER_LENGTH - 1; index >= 0; index--) {
            frame[index] = (byte) (length & 0xFF);
            length >>>= 8;
        }
        System.arraycopy(payload, 0, frame, HEADER_LENGTH, payload.length);
        return frame;
    }

    public String decode(byte[] frame, String charsetName) {
        if (frame == null || frame.length < HEADER_LENGTH) {
            throw new IllegalArgumentException("Socket 帧长度不足");
        }
        long length = 0;
        for (int index = 0; index < HEADER_LENGTH; index++) {
            length = (length << 8) | (frame[index] & 0xFF);
        }
        if (length < 0 || length > Integer.MAX_VALUE
                || (int) length != frame.length - HEADER_LENGTH) {
            throw new IllegalArgumentException("Socket 帧长度头不匹配");
        }
        byte[] payload = new byte[(int) length];
        System.arraycopy(frame, HEADER_LENGTH, payload, 0, (int) length);
        return new String(payload, Charset.forName(charsetName));
    }
}