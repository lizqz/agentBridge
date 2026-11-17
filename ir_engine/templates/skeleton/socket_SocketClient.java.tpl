package ${package};

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.Socket;

/** TCP 出向客户端：发送完整帧并读取完整响应帧。 */
public class SocketClient {
    private static final int MAX_FRAME_BYTES = 16 * 1024 * 1024;
    private final SocketFrameCodec frameCodec;

    public SocketClient(SocketFrameCodec frameCodec) {
        this.frameCodec = frameCodec;
    }

    public byte[] prepareFrame(String message, String charset) {
        return frameCodec.encode(message, charset);
    }

    public byte[] send(String address, byte[] frame) {
        String[] parts = address == null ? new String[0] : address.split(":", 2);
        if (parts.length != 2) {
            throw new IllegalArgumentException("Socket 地址必须为 host:port");
        }
        try (Socket socket = new Socket(parts[0], Integer.parseInt(parts[1]))) {
            DataOutputStream output = new DataOutputStream(socket.getOutputStream());
            output.write(frame);
            output.flush();
            DataInputStream input = new DataInputStream(socket.getInputStream());
            byte[] header = new byte[SocketFrameCodec.HEADER_LENGTH];
            input.readFully(header);
            long length = 0;
            for (byte value : header) {
                length = (length << 8) | (value & 0xFF);
            }
            if (length < 0 || length > MAX_FRAME_BYTES) {
                throw new IOException("非法 Socket 响应帧长度: " + length);
            }
            byte[] payload = new byte[(int) length];
            input.readFully(payload);
            byte[] response = new byte[header.length + payload.length];
            System.arraycopy(header, 0, response, 0, header.length);
            System.arraycopy(payload, 0, response, header.length, payload.length);
            return response;
        } catch (IOException error) {
            throw new IllegalStateException(
                    "Socket 调用失败: " + error.getMessage(), error);
        }
    }
}