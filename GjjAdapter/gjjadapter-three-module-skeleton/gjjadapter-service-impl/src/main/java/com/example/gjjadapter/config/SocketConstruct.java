package com.example.gjjadapter.config;

import com.example.gjjadapter.constent.Const;
import com.example.gjjadapter.controller.ExampleQueryController;
import com.example.gjjadapter.controller.TransportRequest;
import com.example.gjjadapter.controller.TransportResponse;
import com.example.gjjadapter.socket.SocketFrameCodec;
import com.example.gjjadapter.socket.SocketGatewayServer;
import com.example.gjjadapter.socket.TransactionCodeRouter;
import com.example.gjjadapter.socket.TransactionHandler;
import com.example.gjjadapter.utils.MessageCodec;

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
