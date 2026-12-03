package ${package};

import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;
import ${base_package}.utils.MessageCodec;
${crypto_transport_imports}
/** TCP 入口：从协议帧头取交易码并按交易码分发，响应回填同一帧头。 */
public class SocketGatewayServer {
    private final String listenerRegionId;
    private final RegionProfileRegistry profileRegistry;
    private final ${frame_codec_class} frameCodec;
    private final MessageCodec envelopeCodec;
    private final TransactionCodeRouter router;
    private final String nodeNumber;
${crypto_transport_field}
    public SocketGatewayServer(
            String listenerRegionId,
            RegionProfileRegistry profileRegistry,
            ${frame_codec_class} frameCodec,
            MessageCodec envelopeCodec,
            TransactionCodeRouter router,
            String nodeNumber${crypto_transport_ctor_param}) {
        this.listenerRegionId = listenerRegionId;
        this.profileRegistry = profileRegistry;
        this.frameCodec = frameCodec;
        this.envelopeCodec = envelopeCodec;
        this.router = router;
        this.nodeNumber = nodeNumber;
${crypto_transport_assignment}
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
            request.setBody(decryptBody(request.getTransactionCode(), requestText));
            TransportResponse response = router.route(request);
            String plain = response.getMessage() == null ? "" : response.getMessage();
            return frameCodec.encode(
                    encryptBody(request.getTransactionCode(), plain),
                    charset, transactionCode, nodeNumber, messageId, null);
        } catch (RuntimeException error) {
            // 文档约定：ResCode 为 0 表示正常、其它表示错误，出错信息可放在消息体中；
            // 这里只回填结果码，具体错误由服务端日志记录。
            return frameCodec.encode(
                    "", charset, transactionCode, nodeNumber, messageId, "1");
        }
    }

    /**
     * 传输层解密钩子：启用加解密时与 HTTP 共用 CryptoTransport。
     *
     * <p>SOCKET 帧头暂未定义 secret/iv 载体，静态整包方案可直接使用；
     * 数字信封或随机 IV 方案需先扩展帧头字段。
     */
    private String decryptBody(String transactionCode, String body) {
${crypto_transport_decrypt_body}
    }

    /** 传输层加密钩子：启用加解密时与 HTTP 共用 CryptoTransport。 */
    private String encryptBody(String transactionCode, String body) {
${crypto_transport_encrypt_body}
    }}
