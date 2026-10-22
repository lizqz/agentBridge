package com.example.adapter.entry;

import com.example.adapter.adaptation.MessageCodec;
import com.example.adapter.crypto.CipherResult;
import com.example.adapter.crypto.CryptoConfig;

/**
 * HTTP 入口(对标真实工程的 Controller):一交易一端点。统一链路:
 *   开关判断 → 解密(边界解密点)→ String->DTO → 分发(方法级 / 直连 manager 旁路)
 *   → 业务 → 出向加密 → 返回。
 * 注:框架注解按目标框架填(Spring @RestController / 行内父框架);此处仅示结构。
 */
public class GatewayController {

    private CryptoConfig cryptoConfig;
    private MessageCodec codec;
    private TransactionRouter router;

    /**
     * 一个交易端点的通用骨架(以查询类为例:入向解密、响应可直出)。
     * @param txCode 交易标识(用于选加解密方案 + 路由)
     * @param body   密文业务体(对标 @RequestBody)
     * @param secret 加密会话密钥(对标 @RequestHeader;信封方案用,静态方案可无)
     */
    public String onTransaction(String txCode, String body, String secret) {
        // (1) 开关判断:关 → 明文直通
        // (2) 解密:CryptoProvider p = cryptoConfig.resolve(region, txCode); String plain = p.decrypt(secret, body);
        // (3) String -> DTO:codec.decode(plain, XxxRequest.class)
        // (4) 分发:router.route(txCode, dto)  —— 或单据类"直连 manager"旁路
        // (5) 出向加密(如需):CipherResult r = p.encrypt(respPlain); secret 回 header, message 回 body
        // (6) 返回
        return null; // TODO
    }
}
