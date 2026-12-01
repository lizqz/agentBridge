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
        String requestText = frameCodec.decode(frame, profile.getCharset());
        try {
            TransportRequest request = new TransportRequest();
            request.setRegionId(listenerRegionId);
            request.setTransactionCode(transactionCode.isEmpty()
                    ? envelopeCodec.transactionCode(requestText) : transactionCode);
            request.setBody(requestText);
            TransportResponse response = router.route(request);
            String body = response.getMessage() == null ? "" : response.getMessage();
            return frameCodec.encode(
                    body, profile.getCharset(), transactionCode, nodeNumber);
        } catch (RuntimeException error) {
            return frameCodec.encode(
                    errorResponse(error, transactionCode),
                    profile.getCharset(), transactionCode, nodeNumber);
        }
    }

    private String errorResponse(RuntimeException error, String transactionCode) {
        String message = error.getMessage() == null ? "交易处理失败" : error.getMessage();
        return "<message><head><field name=\"TxCode\">" + escape(transactionCode)
                + "</field></head><body>"
                + "<field name=\"responseCode\">999999</field>"
                + "<field name=\"responseMessage\">" + escape(message)
                + "</field></body></message>";
    }

    private String escape(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\"", "&quot;");
    }
}