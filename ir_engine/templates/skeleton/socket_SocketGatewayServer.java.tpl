package ${package};

import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;
import ${base_package}.utils.MessageCodec;

/** TCP 入口：从协议帧头取交易码并按交易码分发，响应回填同一帧头。 */
public class SocketGatewayServer {
    private final String listenerRegionId;
    private final RegionProfileRegistry profileRegistry;
    private final ${frame_codec_class} frameCodec;
    private final MessageCodec envelopeCodec;
    private final TransactionCodeRouter router;
    private final String nodeNumber;

    public SocketGatewayServer(
            String listenerRegionId,
            RegionProfileRegistry profileRegistry,
            ${frame_codec_class} frameCodec,
            MessageCodec envelopeCodec,
            TransactionCodeRouter router,
            String nodeNumber) {
        this.listenerRegionId = listenerRegionId;
        this.profileRegistry = profileRegistry;
        this.frameCodec = frameCodec;
        this.envelopeCodec = envelopeCodec;
        this.router = router;
        this.nodeNumber = nodeNumber;
    }

    public byte[] handle(byte[] frame) {
        RegionProfile profile = profileRegistry.load(listenerRegionId);
        String transactionCode = frameCodec.transactionCode(frame);
        String messageId = frameCodec.messageId(frame);
        String charset = frameCodec.charsetOf(frame);
        if (charset.isEmpty()) {
            charset = profile.getCharset();
        }
        String requestText = frameCodec.decode(frame, charset);
        try {
            TransportRequest request = new TransportRequest();
            request.setRegionId(listenerRegionId);
            request.setTransactionCode(transactionCode.isEmpty()
                    ? envelopeCodec.transactionCode(requestText) : transactionCode);
            request.setBody(requestText);
            TransportResponse response = router.route(request);
            String body = response.getMessage() == null ? "" : response.getMessage();
            return frameCodec.encode(
                    body, charset, transactionCode, nodeNumber, messageId, null);
        } catch (RuntimeException error) {
            // 文档约定：ResCode 为 0 表示正常、其它表示错误，出错信息可放在消息体中；
            // 这里只回填结果码，具体错误由服务端日志记录。
            return frameCodec.encode(
                    "", charset, transactionCode, nodeNumber, messageId, "1");
        }
    }
}
