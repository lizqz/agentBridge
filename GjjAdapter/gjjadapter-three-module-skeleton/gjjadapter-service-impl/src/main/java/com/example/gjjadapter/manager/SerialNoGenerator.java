package com.example.gjjadapter.manager;

/** 业务流水号生成器；生产环境通常由 Redis 实现。 */
public interface SerialNoGenerator {
    String next(String regionId, String transactionCode);
}
