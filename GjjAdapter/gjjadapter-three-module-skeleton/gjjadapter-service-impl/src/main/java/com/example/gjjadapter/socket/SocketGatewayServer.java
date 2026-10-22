package com.example.gjjadapter.socket;

import com.example.gjjadapter.config.RegionProfile;
import com.example.gjjadapter.config.RegionProfileRegistry;
import com.example.gjjadapter.controller.TransportRequest;
import com.example.gjjadapter.controller.TransportResponse;
import com.example.gjjadapter.utils.MessageCodec;

/** TCP 入口骨架：帧解码后按交易码分发，再编码响应帧。 */
public class SocketGatewayServer {
    private final String listenerRegionId;
    private final RegionProfileRegistry profileRegistry;
    private final SocketFrameCodec frameCodec;
    private final MessageCodec envelopeCodec;
    private final TransactionCodeRouter router;

    public SocketGatewayServer(
            String listenerRegionId,
            RegionProfileRegistry profileRegistry,
            SocketFrameCodec frameCodec,
            MessageCodec envelopeCodec,
            TransactionCodeRouter router) {
        this.listenerRegionId = listenerRegionId;
        this.profileRegistry = profileRegistry;
        this.frameCodec = frameCodec;
        this.envelopeCodec = envelopeCodec;
        this.router = router;
    }

    public byte[] handle(byte[] frame) {
        RegionProfile profile = profileRegistry.load(listenerRegionId);
        String requestText = frameCodec.decode(frame, profile.getCharset());
        TransportRequest request = envelopeCodec.decode(requestText, TransportRequest.class);
        request.setRegionId(listenerRegionId);
        TransportResponse response = router.route(request);
        return frameCodec.encode(envelopeCodec.encode(response), profile.getCharset());
    }
}
