package ${package};

import java.nio.charset.Charset;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 定长帧编解码：${frame_layout_comment}。
 *
 * <p>帧段顺序、字节宽度与填充方向全部来自 IR 的 frameFields；变长报文由
 * ${payload_length_field} 回填长度。定长数字字段按 ASCII 数字字符串传输，
 * 不足宽度时按 IR 声明的填充方向补空格。
 */
public class BinaryFrameCodec {
    public static final int FRAME_PREFIX_LENGTH = ${frame_prefix_bytes};
    public static final int FRAME_TRAILER_LENGTH = ${frame_trailer_bytes};
    public static final int MAX_FRAME_BYTES = ${max_frame_bytes};
    private static final String DEFAULT_CHARSET = ${default_charset};
    private static final int PAYLOAD_LENGTH_OFFSET = ${payload_length_offset};
    private static final int PAYLOAD_LENGTH_BYTES = ${payload_length_bytes};
    private static final int MESSAGE_LENGTH_OFFSET = ${message_length_offset};
    private static final int MESSAGE_LENGTH_BYTES = ${message_length_bytes};
    private static final AtomicLong SEQUENCE = new AtomicLong(0L);
    private static final Charset ASCII = Charset.forName("US-ASCII");

    private static final class Segment {
        private final String name;
        private final int length;
        private final String role;
        private final String constant;
        private final String padding;

        private Segment(
                String name, int length, String role,
                String constant, String padding) {
            this.name = name;
            this.length = length;
            this.role = role;
            this.constant = constant;
            this.padding = padding;
        }
    }

    private static final Segment[] SEGMENTS = new Segment[] {
${frame_segments_java}
    };

    public byte[] encode(
            String message, String charsetName, String transactionCode) {
        return encode(message, charsetName, transactionCode, null);
    }

    public byte[] encode(
            String message, String charsetName,
            String transactionCode, String ignoredNodeNumber) {
        String charset = charsetName == null || charsetName.isEmpty()
                ? DEFAULT_CHARSET : charsetName;
        byte[] payload = message == null
                ? new byte[0] : message.getBytes(Charset.forName(charset));
        byte[] frame = new byte[FRAME_PREFIX_LENGTH + payload.length
                + FRAME_TRAILER_LENGTH];
        int offset = 0;
        for (Segment segment : SEGMENTS) {
            if ("PAYLOAD".equals(segment.role)) {
                System.arraycopy(payload, 0, frame, offset, payload.length);
                offset += payload.length;
                continue;
            }
            if ("PAYLOAD_LENGTH".equals(segment.role)) {
                writeNumber(frame, offset, segment.length, payload.length);
            } else if ("MESSAGE_LENGTH".equals(segment.role)) {
                writeNumber(frame, offset, segment.length,
                        frame.length - PAYLOAD_LENGTH_OFFSET);
            } else if ("SEQUENCE".equals(segment.role)) {
                writeText(frame, offset, segment.length,
                        String.valueOf(SEQUENCE.incrementAndGet()),
                        segment.padding);
            } else if ("TRANSACTION_CODE".equals(segment.role)) {
                writeText(frame, offset, segment.length,
                        transactionCode, segment.padding);
            } else if ("RESULT_CODE".equals(segment.role)) {
                writeText(frame, offset, segment.length,
                        segment.constant == null ? "0" : segment.constant,
                        segment.padding);
            } else if ("ENCODING".equals(segment.role)) {
                writeText(frame, offset, segment.length,
                        "UTF-8".equalsIgnoreCase(charset) ? "1" : "0",
                        segment.padding);
            } else if ("RESERVED".equals(segment.role)
                    && segment.constant == null) {
                fillSpaces(frame, offset, segment.length);
            } else {
                writeText(frame, offset, segment.length,
                        segment.constant, segment.padding);
            }
            offset += segment.length;
        }
        return frame;
    }

    public int payloadLength(byte[] frame) {
        if (frame == null || frame.length < FRAME_PREFIX_LENGTH) {
            throw new IllegalArgumentException("Socket 帧头长度不足");
        }
        long length = readNumber(
                frame, PAYLOAD_LENGTH_OFFSET, PAYLOAD_LENGTH_BYTES);
        if (length < 0 || length > MAX_FRAME_BYTES) {
            throw new IllegalArgumentException("Socket 帧长度非法: " + length);
        }
        return (int) length;
    }

    public String transactionCode(byte[] frame) {
        int offset = offsetOf("TRANSACTION_CODE");
        if (offset < 0) {
            return "";
        }
        return readText(frame, offset, lengthOf("TRANSACTION_CODE"));
    }

    public String decode(byte[] frame, String charsetName) {
        int payloadLength = payloadLength(frame);
        if (frame.length != FRAME_PREFIX_LENGTH + payloadLength
                + FRAME_TRAILER_LENGTH) {
            throw new IllegalArgumentException("Socket 帧长度与帧头不一致");
        }
        String charset = charsetName == null || charsetName.isEmpty()
                ? DEFAULT_CHARSET : charsetName;
        return new String(frame, FRAME_PREFIX_LENGTH, payloadLength,
                Charset.forName(charset));
    }

    private static int offsetOf(String role) {
        int offset = 0;
        for (Segment segment : SEGMENTS) {
            if (role.equals(segment.role)) {
                return offset;
            }
            offset += segment.length;
        }
        return -1;
    }

    private static int lengthOf(String role) {
        for (Segment segment : SEGMENTS) {
            if (role.equals(segment.role)) {
                return segment.length;
            }
        }
        return 0;
    }

    private static void writeNumber(
            byte[] frame, int offset, int width, long value) {
        writeText(frame, offset, width, String.valueOf(value), "LEFT");
    }

    private static void writeText(
            byte[] frame, int offset, int width,
            String value, String padding) {
        fillSpaces(frame, offset, width);
        if (value == null || value.isEmpty()) {
            return;
        }
        byte[] raw = value.getBytes(ASCII);
        if (raw.length > width) {
            throw new IllegalArgumentException(
                    "定长字段超出宽度: " + value + " > " + width);
        }
        int start = offset;
        if ("LEFT".equals(padding)) {
            start = offset + width - raw.length;
        }
        System.arraycopy(raw, 0, frame, start, raw.length);
    }

    private static void fillSpaces(byte[] frame, int offset, int width) {
        for (int index = 0; index < width; index++) {
            frame[offset + index] = (byte) ' ';
        }
    }

    private static long readNumber(byte[] frame, int offset, int width) {
        String text = readText(frame, offset, width);
        if (text.isEmpty()) {
            return 0L;
        }
        try {
            return Long.parseLong(text);
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException("非法定长数字字段: " + text);
        }
    }

    private static String readText(byte[] frame, int offset, int width) {
        return new String(frame, offset, width, ASCII).trim();
    }
}
