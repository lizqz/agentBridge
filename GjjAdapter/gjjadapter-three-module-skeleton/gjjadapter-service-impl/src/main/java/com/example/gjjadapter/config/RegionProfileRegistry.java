package com.example.gjjadapter.config;

/** 按地区标识加载配置；生产实现由配置中心提供。 */
public interface RegionProfileRegistry {
    RegionProfile load(String regionId);
}
