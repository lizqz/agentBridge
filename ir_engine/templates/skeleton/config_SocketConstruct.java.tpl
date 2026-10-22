package ${package};

import ${base_package}.constent.Const;
import ${base_package}.controller.ExampleQueryController;
import ${base_package}.controller.TransportRequest;
import ${base_package}.controller.TransportResponse;
import ${base_package}.socket.SocketFrameCodec;
import ${base_package}.socket.SocketGatewayServer;
import ${base_package}.socket.TransactionCodeRouter;
import ${base_package}.socket.TransactionHandler;
import ${base_package}.utils.MessageCodec;

/** Socket 监听器、帧编解码器和交易码路由装配。 */
public class SocketConstruct {
    public SocketGatewayServer gateway(
            String listenerRegionId,
            RegionProfileRegistry profileRegistry,
            MessageCodec envelopeCodec,
            final ExampleQueryController controller) {
        TransactionCodeRouter router = new TransactionCodeRouter();
        router.register(Const.TX_A, new TransactionHandler() {
            @Override
            public TransportResponse handle(TransportRequest request) {
                return controller.exampleQuery(request);
            }
        });
        return new SocketGatewayServer(listenerRegionId, profileRegistry,
                new SocketFrameCodec(), envelopeCodec, router);
    }
}
