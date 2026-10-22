package com.example.adapter.downstream;

/** 下游 B:平台查询(对标公共服务平台类下游)。桩。 */
public class PlatformDownstreamClient implements DownstreamClient {
    @Override public Object call(Object req) { return null; /* TODO: 平台查询 */ }
    @Override public String name() { return "downstream-platform"; }
}
