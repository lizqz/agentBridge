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

    /** 银行标识识别码（定长右补空格），由部署配置提供；文档未给定时为空串。 */
    private final String bankIdentifier;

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

    public BinaryFrameCodec() {
        this(System.getProperty("adapter.socket.bank-id", ""));
    }

    public BinaryFrameCodec(String bankIdentifier) {
        this.bankIdentifier = bankIdentifier == null ? "" : bankIdentifier;
    }

    public byte[] encode(
            String message, String charsetName, String transactionCode) {
        return encode(message, charsetName, transactionCode, null, null, null);
    }

    public byte[] encode(
            String message, String charsetName,
            String transactionCode, String ignoredNodeNumber) {
        return encode(
                message, charsetName, transactionCode, ignoredNodeNumber,
                null, null);
    }

    /**
     * 编码一帧。
     *
     * @param messageId  应答必须复用请求的流水号；为空时按自增流水号生成
     * @param resultCode 交易结果码；为空时使用帧定义中的默认值
     */
    public byte[] encode(
            String message, String charsetName, String transactionCode,
            String ignoredNodeNumber, String messageId, String resultCode) {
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
                String sequence = messageId == null || messageId.isEmpty()
                        ? String.valueOf(SEQUENCE.incrementAndGet()) : messageId;
                writeText(frame, offset, segment.length,
                        sequence, segment.padding);
            } else if ("TRANSACTION_CODE".equals(segment.role)) {
                writeText(frame, offset, segment.length,
                        transactionCode, segment.padding);
            } else if ("RESULT_CODE".equals(segment.role)) {
                String code = resultCode == null || resultCode.isEmpty()
                        ? segment.constant : resultCode;
                writeText(frame, offset, segment.length,
                        code == null ? "0" : code, segment.padding);
            } else if ("ENCODING".equals(segment.role)) {
                writeText(frame, offset, segment.length,
                        "UTF-8".equalsIgnoreCase(charset) ? "1" : "0",
                        segment.padding);
            } else if ("BANK_ID".equals(segment.role)
                    && segment.constant == null) {
                writeText(frame, offset, segment.length,
                        bankIdentifier, segment.padding);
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

    /** 读取请求流水号，应答必须原样回填该值。 */
    public String messageId(byte[] frame) {
        int offset = offsetOf("SEQUENCE");
        if (offset < 0 || frame == null || frame.length < FRAME_PREFIX_LENGTH) {
            return "";
        }
        return readText(frame, offset, lengthOf("SEQUENCE"));
    }

    /** 读取应答帧中的结果码；帧内无结果码段时返回空串。 */
    public String resultCode(byte[] frame) {
        int offset = offsetOf("RESULT_CODE");
        if (offset < 0 || frame == null || frame.length < FRAME_PREFIX_LENGTH) {
            return "";
        }
        return readText(frame, offset, lengthOf("RESULT_CODE"));
    }

    /** 按帧头“编码方式”返回报文编码：空或 0 为 GBK，1 为 UTF-8。 */
    public String charsetOf(byte[] frame) {
        int offset = offsetOf("ENCODING");
        if (offset < 0 || frame == null || frame.length < FRAME_PREFIX_LENGTH) {
            return "";
        }
        String flag = readText(frame, offset, lengthOf("ENCODING"));
        if (flag.isEmpty() || "0".equals(flag)) {
            return "GBK";
        }
        if ("1".equals(flag)) {
            return "UTF-8";
        }
        return "";
    }

    public String decode(byte[] frame, String charsetName) {
        int payloadLength = payloadLength(frame);
        if (frame.length != FRAME_PREFIX_LENGTH + payloadLength
                + FRAME_TRAILER_LENGTH) {
            throw new IllegalArgumentException("Socket 帧长度与帧头不一致");
        }
        verifyTrailer(frame, payloadLength);
        String charset = charsetName == null || charsetName.isEmpty()
                ? DEFAULT_CHARSET : charsetName;
        return new String(frame, FRAME_PREFIX_LENGTH, payloadLength,
                Charset.forName(charset));
    }

    /**
     * 校验帧尾定长标记（如 EndSign）：IR 声明了常量时，实际值必须与之一致。
     *
     * <p>帧尾标记是银行侧识别报文结束的关键位，标记非 0 通常意味着报文被截断
     * 或链路串包，必须拒绝而不是继续解析。
     */
    private static void verifyTrailer(byte[] frame, int payloadLength) {
        if (FRAME_TRAILER_LENGTH <= 0) {
            return;
        }
        int offset = FRAME_PREFIX_LENGTH + payloadLength;
        boolean payloadSeen = false;
        for (Segment segment : SEGMENTS) {
            if ("PAYLOAD".equals(segment.role)) {
                payloadSeen = true;
                continue;
            }
            if (!payloadSeen) {
                continue;
            }
            if ("TRAILER".equals(segment.role) && segment.constant != null) {
                String actual = readText(frame, offset, segment.length);
                if (!segment.constant.equals(actual)) {
                    throw new IllegalArgumentException(
                            "帧尾标记非法: " + actual + "，期望 " + segment.constant);
                }
            }
            offset += segment.length;
        }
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
