package ${package};

import java.nio.charset.Charset;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * 协议帧编解码：{@code header(16) + length(4, 网络字节序) + data}。
 *
 * <p>header = 节点号(6) + 交易类型标识(1) + 交易码(7, 不足补 0) + 保留(2)。
 * 字段宽度、字节序与长度口径由 IR 生成，默认值来自接口文档 V2.0.4。
 */
public class SocketFrameCodec {
    public static final int HEADER_LENGTH = ${header_bytes};
    public static final int LENGTH_BYTES = ${length_bytes};
    public static final int FRAME_PREFIX_LENGTH = HEADER_LENGTH + LENGTH_BYTES;
    private static final boolean LENGTH_INCLUDES_HEADER = ${length_includes_header};
    private static final boolean BIG_ENDIAN = ${byte_order_big};
    private static final int NODE_NUMBER_BYTES = ${node_number_bytes};
    private static final int TRANSACTION_TYPE_BYTES = ${transaction_type_bytes};
    private static final int TRANSACTION_CODE_BYTES = ${transaction_code_bytes};
    private static final int RESERVED_BYTES = ${reserved_bytes};
    private static final Set<String> SIGN_ON_CODES = new HashSet<String>(
            ${sign_on_codes_java});
    private static final String DEFAULT_NODE_NUMBER = ${node_number};

    public byte[] encode(String message, String charsetName, String transactionCode) {
        return encode(message, charsetName, transactionCode, DEFAULT_NODE_NUMBER);
    }

    public byte[] encode(
            String message, String charsetName, String transactionCode, String nodeNumber) {
        byte[] payload = message.getBytes(Charset.forName(charsetName));
        int declaredLength = LENGTH_INCLUDES_HEADER
                ? FRAME_PREFIX_LENGTH + payload.length : payload.length;
        byte[] frame = new byte[FRAME_PREFIX_LENGTH + payload.length];
        int offset = 0;
        writeFixed(frame, offset, NODE_NUMBER_BYTES, nodeNumber);
        offset += NODE_NUMBER_BYTES;
        writeFixed(frame, offset, TRANSACTION_TYPE_BYTES,
                SIGN_ON_CODES.contains(transactionCode) ? "1" : "0");
        offset += TRANSACTION_TYPE_BYTES;
        writeFixed(frame, offset, TRANSACTION_CODE_BYTES, transactionCode);
        offset += TRANSACTION_CODE_BYTES;
        // 保留字节保持 0，不写入。
        if (offset + RESERVED_BYTES != HEADER_LENGTH) {
            throw new IllegalStateException("Socket header 宽度与 IR 配置不一致");
        }
        writeLength(frame, HEADER_LENGTH, declaredLength);
        System.arraycopy(payload, 0, frame, FRAME_PREFIX_LENGTH, payload.length);
        return frame;
    }

    /** 该帧型没有独立流水号字段，应答流水号由协议默认规则处理。 */
    public String messageId(byte[] frame) {
        return "";
    }

    /** 该帧型没有编码方式字段，报文编码由 RegionProfile 决定。 */
    public String charsetOf(byte[] frame) {
        return "";
    }

    public byte[] encode(
            String message, String charsetName, String transactionCode,
            String nodeNumber, String messageId, String resultCode) {
        return encode(message, charsetName, transactionCode, nodeNumber);
    }

    public int payloadLength(byte[] frame) {
        if (frame == null || frame.length < FRAME_PREFIX_LENGTH) {
            throw new IllegalArgumentException("Socket 帧头长度不足");
        }
        long declaredLength = readLength(frame, HEADER_LENGTH);
        long payloadLength = LENGTH_INCLUDES_HEADER
                ? declaredLength - FRAME_PREFIX_LENGTH : declaredLength;
        if (payloadLength < 0 || payloadLength > Integer.MAX_VALUE) {
            throw new IllegalArgumentException("Socket 帧长度非法: " + declaredLength);
        }
        return (int) payloadLength;
    }

    public String transactionCode(byte[] frame) {
        if (frame == null || frame.length < HEADER_LENGTH) {
            throw new IllegalArgumentException("Socket 帧头长度不足");
        }
        return readFixed(frame, NODE_NUMBER_BYTES + TRANSACTION_TYPE_BYTES,
                TRANSACTION_CODE_BYTES);
    }

    public String decode(byte[] frame, String charsetName) {
        int payloadLength = payloadLength(frame);
        if (frame.length != FRAME_PREFIX_LENGTH + payloadLength) {
            throw new IllegalArgumentException("Socket 帧长度头不匹配");
        }
        byte[] payload = new byte[payloadLength];
        System.arraycopy(frame, FRAME_PREFIX_LENGTH, payload, 0, payloadLength);
        return new String(payload, Charset.forName(charsetName));
    }

    private void writeLength(byte[] frame, int offset, long length) {
        for (int index = 0; index < LENGTH_BYTES; index++) {
            int shift = BIG_ENDIAN
                    ? (LENGTH_BYTES - 1 - index) * 8 : index * 8;
            frame[offset + index] = (byte) ((length >>> shift) & 0xFF);
        }
    }

    private long readLength(byte[] frame, int offset) {
        long length = 0;
        for (int index = 0; index < LENGTH_BYTES; index++) {
            int shift = BIG_ENDIAN
                    ? (LENGTH_BYTES - 1 - index) * 8 : index * 8;
            length |= ((long) (frame[offset + index] & 0xFF)) << shift;
        }
        return length;
    }

    private void writeFixed(byte[] frame, int offset, int width, String value) {
        if (width <= 0 || value == null || value.isEmpty()) {
            return;
        }
        byte[] raw = value.getBytes(Charset.forName("US-ASCII"));
        System.arraycopy(raw, 0, frame, offset, Math.min(raw.length, width));
    }

    private String readFixed(byte[] frame, int offset, int width) {
        int end = offset;
        while (end < offset + width && frame[end] != 0) {
            end++;
        }
        return new String(frame, offset, end - offset, Charset.forName("US-ASCII"));
    }
}