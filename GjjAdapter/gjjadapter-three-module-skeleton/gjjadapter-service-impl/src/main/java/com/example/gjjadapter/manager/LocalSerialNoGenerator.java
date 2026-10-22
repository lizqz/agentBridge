package com.example.gjjadapter.manager;

import java.util.concurrent.atomic.AtomicLong;

/** 仅供本地联调的进程内流水号生成器。 */
public class LocalSerialNoGenerator implements SerialNoGenerator {
    private final AtomicLong sequence = new AtomicLong();

    @Override
    public String next(String regionId, String transactionCode) {
        return regionId + '-' + transactionCode + '-' + sequence.incrementAndGet();
    }
}
