package ${package};

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.Socket;

/** TCP 出向客户端：按同一协议帧格式发送请求并读取完整响应帧。 */
public class SocketClient {
    private static final int MAX_FRAME_BYTES = ${max_frame_bytes};
    private static final int TIMEOUT_MILLIS = ${timeout_seconds} * 1000;
    private static final int TRAILER_BYTES = ${frame_trailer_bytes};
    private final ${frame_codec_class} frameCodec;

    public SocketClient(${frame_codec_class} frameCodec) {
        this.frameCodec = frameCodec;
    }

    public byte[] prepareFrame(
            String message, String charset, String transactionCode) {
        return frameCodec.encode(message, charset, transactionCode);
    }

    public byte[] send(String address, byte[] frame) {
        String[] parts = address == null ? new String[0] : address.split(":", 2);
        if (parts.length != 2) {
            throw new IllegalArgumentException("Socket 地址必须为 host:port");
        }
        try (Socket socket = new Socket(parts[0], Integer.parseInt(parts[1]))) {
            socket.setSoTimeout(TIMEOUT_MILLIS);
            DataOutputStream output = new DataOutputStream(socket.getOutputStream());
            output.write(frame);
            output.flush();
            DataInputStream input = new DataInputStream(socket.getInputStream());
            byte[] prefix = new byte[${frame_codec_class}.FRAME_PREFIX_LENGTH];
            input.readFully(prefix);
            int payloadLength = frameCodec.payloadLength(prefix);
            if (payloadLength > MAX_FRAME_BYTES) {
                throw new IOException("非法 Socket 响应帧长度: " + payloadLength);
            }
            byte[] payload = new byte[payloadLength];
            input.readFully(payload);
            byte[] trailer = new byte[TRAILER_BYTES];
            input.readFully(trailer);
            byte[] response = new byte[prefix.length + payload.length
                    + trailer.length];
            System.arraycopy(prefix, 0, response, 0, prefix.length);
            System.arraycopy(payload, 0, response, prefix.length, payload.length);
            System.arraycopy(trailer, 0, response, prefix.length + payload.length,
                    trailer.length);
            return response;
        } catch (IOException error) {
            throw new IllegalStateException(
                    "Socket 调用失败: " + error.getMessage(), error);
        }
    }
}