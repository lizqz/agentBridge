package com.example.adapter.config;

/** 地区档案注册表:按 regionId 加载/缓存 RegionProfile(来自配置中心/文件)。 */
public interface RegionProfileRegistry {
    RegionProfile load(String regionId);
}
