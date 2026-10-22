package com.example.gjjadapter.manager;

/** Redis 流水号占位；接入行内 Redis 客户端后实现原子递增。 */
public class RedisSerialNoGenerator implements SerialNoGenerator {
    @Override
    public String next(String regionId, String transactionCode) {
        throw new UnsupportedOperationException("TODO(接入): 使用 Redis 生成流水号");
    }
}
