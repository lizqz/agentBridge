package ${package};

import ${base_package}.socket.SocketGatewayServer;
import ${base_package}.socket.SocketServer;
import ${base_package}.utils.JsonMessageCodec;
import ${base_package}.utils.MessageCodecRegistry;
import ${base_package}.utils.XmlMessageCodec;
import ${base_package}.utils.crypto.GeneratedCryptoBootstrap;

/** 顶层装配入口；启动 SOCKET 监听并装载地区档案。 */
public class ApplicationConstruct {
    public void initialize() {
${socket_start_block}
    }
}