package ${package};

import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;
import ${base_package}.utils.MessageCodec;

/** TCP 入口：帧解码后按交易码字段分发，再编码响应帧。 */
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
        try {
            TransportRequest request = new TransportRequest();
            request.setRegionId(listenerRegionId);
            request.setTransactionCode(envelopeCodec.transactionCode(requestText));
            request.setBody(requestText);
            TransportResponse response = router.route(request);
            String body = response.getMessage() == null ? "" : response.getMessage();
            return frameCodec.encode(body, profile.getCharset());
        } catch (RuntimeException error) {
            return frameCodec.encode(errorResponse(error), profile.getCharset());
        }
    }

    private String errorResponse(RuntimeException error) {
        String message = error.getMessage() == null ? "交易处理失败" : error.getMessage();
        return "<response><JYDM></JYDM><body><responseCode>999999</responseCode>"
                + "<responseMessage>" + escape(message)
                + "</responseMessage></body></response>";
    }

    private String escape(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\"", "&quot;");
    }
}