package com.example.adapter.downstream;

/** 下游调用抽象 —— 多源可插拔(ESB/SOAP、平台查询、出向 TCP socket、DB)。 */
public interface DownstreamClient {
    /** 发起一次下游调用。req/resp 类型由具体交易决定。 */
    Object call(Object req);
    String name();
}
