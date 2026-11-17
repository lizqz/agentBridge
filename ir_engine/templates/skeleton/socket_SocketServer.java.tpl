package ${package};

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.net.ServerSocket;
import java.net.Socket;

/** 阻塞式 TCP 监听器：按 SocketFrameCodec 的长度头读取完整帧并交给网关。 */
public class SocketServer {
    private static final int MAX_FRAME_BYTES = 16 * 1024 * 1024;
    private final int port;

    public SocketServer(int port) {
        this.port = port;
    }

    public void start(final SocketGatewayServer gateway) {
        try (ServerSocket server = new ServerSocket(port)) {
            System.out.println("Socket adapter listening on port " + port);
            while (true) {
                final Socket socket = server.accept();
                Thread worker = new Thread(new Runnable() {
                    @Override
                    public void run() {
                        handle(socket, gateway);
                    }
                }, "adapter-socket-client");
                worker.start();
            }
        } catch (IOException error) {
            throw new IllegalStateException(
                    "Socket 服务启动失败: " + error.getMessage(), error);
        }
    }

    private void handle(Socket socket, SocketGatewayServer gateway) {
        try (DataInputStream input = new DataInputStream(socket.getInputStream());
                DataOutputStream output = new DataOutputStream(socket.getOutputStream())) {
            while (true) {
                byte[] header = new byte[SocketFrameCodec.HEADER_LENGTH];
                try {
                    input.readFully(header);
                } catch (EOFException end) {
                    return;
                }
                long length = 0;
                for (byte value : header) {
                    length = (length << 8) | (value & 0xFF);
                }
                if (length < 0 || length > MAX_FRAME_BYTES) {
                    throw new IOException("非法 Socket 帧长度: " + length);
                }
                byte[] payload = new byte[(int) length];
                input.readFully(payload);
                byte[] frame = new byte[header.length + payload.length];
                System.arraycopy(header, 0, frame, 0, header.length);
                System.arraycopy(payload, 0, frame, header.length, payload.length);
                byte[] response = gateway.handle(frame);
                output.write(response);
                output.flush();
            }
        } catch (IOException error) {
            System.err.println("Socket 连接处理失败: " + error.getMessage());
        } finally {
            try {
                socket.close();
            } catch (IOException ignored) {
                // ignore
            }
        }
    }
}