package com.example.gjjadapter.socket;

/** TCP 出向客户端占位；地址和字符集必须由 RegionProfile 传入。 */
public class SocketClient {
    private final SocketFrameCodec frameCodec;

    public SocketClient(SocketFrameCodec frameCodec) {
        this.frameCodec = frameCodec;
    }

    public byte[] prepareFrame(String message, String charset) {
        return frameCodec.encode(message, charset);
    }

    public byte[] send(String address, byte[] frame) {
        throw new UnsupportedOperationException("TODO(接入): 使用行内网络组件发送 Socket 帧");
    }
}
