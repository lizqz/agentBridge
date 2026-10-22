package com.example.adapter.downstream;

/** 下游 A:ESB / SOAP(对标授信类下游)。桩。 */
public class EsbDownstreamClient implements DownstreamClient {
    @Override public Object call(Object req) { return null; /* TODO: SOAP 调用 */ }
    @Override public String name() { return "downstream-esb"; }
}
