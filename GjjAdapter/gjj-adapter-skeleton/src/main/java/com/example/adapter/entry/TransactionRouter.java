package com.example.adapter.entry;

/**
 * 交易路由抽象 —— 两种模式可插拔:
 *   A) 方法级路由:一交易一方法/一端点,由框架(Dubbo/ESB)按接口方法路由,应用内无分发表。
 *   B) 交易码分发:从报文头取交易码 → 查分发表 → 路由到对应处理器(socket 入口常用)。
 * 每对接一个中心按其入口形态选一种,不改上层业务。
 */
public interface TransactionRouter {
    /** 依交易标识(方法名或交易码)找到处理器并执行。 */
    Object route(String txCode, Object request);
}
