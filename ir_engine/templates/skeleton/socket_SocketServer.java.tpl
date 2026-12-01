package ${package};

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** 短连接 TCP 监听器：一次连接读取一帧、返回一帧后立即关闭。 */
public class SocketServer {
    private static final int MAX_FRAME_BYTES = ${max_frame_bytes};
    private static final int TIMEOUT_MILLIS = ${timeout_seconds} * 1000;
    private static final int TRAILER_BYTES = ${frame_trailer_bytes};
    private final SocketGatewayServer gateway;
    private final ${frame_codec_class} frameCodec = new ${frame_codec_class}();
    private final int port;
    private final ExecutorService clients = Executors.newFixedThreadPool(64);
    private volatile boolean running;

    public SocketServer(SocketGatewayServer gateway, int port) {
        this.gateway = gateway;
        this.port = port;
    }

    public void start() {
        if (running) {
            return;
        }
        running = true;
        Thread accept = new Thread(new Runnable() {
            @Override
            public void run() {
                acceptLoop();
            }
        }, "adapter-socket-accept");
        accept.start();
    }

    public void stop() {
        running = false;
        clients.shutdownNow();
    }

    private void acceptLoop() {
        try (ServerSocket server = new ServerSocket(port)) {
            System.out.println("Socket adapter listening on port " + port
                    + ", timeout=" + (TIMEOUT_MILLIS / 1000) + "s");
            while (running) {
                final Socket socket = server.accept();
                clients.submit(new Runnable() {
                    @Override
                    public void run() {
                        handleOne(socket);
                    }
                });
            }
        } catch (IOException error) {
            if (running) {
                System.err.println("Socket 监听失败: " + error.getMessage());
            }
        }
    }

    private void handleOne(Socket socket) {
        try (DataInputStream input = new DataInputStream(socket.getInputStream());
                DataOutputStream output = new DataOutputStream(socket.getOutputStream())) {
            socket.setSoTimeout(TIMEOUT_MILLIS);
            byte[] prefix = new byte[${frame_codec_class}.FRAME_PREFIX_LENGTH];
            input.readFully(prefix);
            int payloadLength = frameCodec.payloadLength(prefix);
            if (payloadLength > MAX_FRAME_BYTES) {
                throw new IOException("非法 Socket 帧长度: " + payloadLength);
            }
            byte[] payload = new byte[payloadLength];
            input.readFully(payload);
            byte[] trailer = new byte[TRAILER_BYTES];
            input.readFully(trailer);
            byte[] frame = new byte[prefix.length + payload.length
                    + trailer.length];
            System.arraycopy(prefix, 0, frame, 0, prefix.length);
            System.arraycopy(payload, 0, frame, prefix.length, payload.length);
            System.arraycopy(trailer, 0, frame, prefix.length + payload.length,
                    trailer.length);
            byte[] response = gateway.handle(frame);
            output.write(response);
            output.flush();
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