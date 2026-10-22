package com.example.adapter.entry;

/**
 * Socket 入口骨架(可插拔的另一种入口,对标"socket + 长度头 + XML 体 + GBK"的中心)。
 * 报文 = N 字节长度头(如 8 字节 %08d,按字节数)+ XML 体;收发同构;可配超时。
 * 与 GatewayController 共用下层:解密 → codec → router → 业务 → 加密。
 */
public class SocketGatewayServer {
    // 结构:accept → readFrame(lengthHeader + body) → 解密 → codec → router → 业务 → 加密 → writeFrame
    public void start(int port) { /* TODO */ }
}
