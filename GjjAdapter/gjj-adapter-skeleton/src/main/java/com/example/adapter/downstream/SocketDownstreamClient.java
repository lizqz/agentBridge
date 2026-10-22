package com.example.adapter.downstream;

/**
 * 出向 TCP 客户端(本应用主动连对端调中心):报文 = 长度头(按字节数)+ XML 体,
 * 收发同构,可配超时;本层不做加解密(明文 over TCP,加解密在边界)。对标下游 socket helper。
 */
public class SocketDownstreamClient implements DownstreamClient {
    @Override public Object call(Object req) { return null; /* TODO: sendAndReceive(addr, port) */ }
    @Override public String name() { return "downstream-socket"; }
}
