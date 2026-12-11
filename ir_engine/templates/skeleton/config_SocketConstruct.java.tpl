package ${package};

import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;
import ${base_package}.socket.${frame_codec_class};
import ${base_package}.socket.SocketGatewayServer;
import ${base_package}.socket.TransactionCodeRouter;
import ${base_package}.socket.TransactionHandler;
import ${base_package}.utils.MessageCodec;
${socket_imports}${crypto_transport_imports}

/** Socket 监听器、帧编解码器和交易码路由装配。 */
public class SocketConstruct {
    public SocketGatewayServer gateway(
            String listenerRegionId,
            RegionProfileRegistry profileRegistry,
            MessageCodec envelopeCodec,
            String nodeNumber${crypto_transport_param}) {
        TransactionCodeRouter router = new TransactionCodeRouter();
${socket_registrations}
        return new SocketGatewayServer(listenerRegionId, profileRegistry,
                new ${frame_codec_class}(), envelopeCodec, router, nodeNumber${crypto_transport_arg});
    }
}