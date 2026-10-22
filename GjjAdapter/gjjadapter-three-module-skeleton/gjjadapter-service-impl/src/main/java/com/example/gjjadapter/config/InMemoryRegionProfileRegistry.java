package com.example.gjjadapter.config;

import java.util.LinkedHashMap;
import java.util.Map;

/** 本地联调注册表；不包含任何真实地区配置。 */
public class InMemoryRegionProfileRegistry implements RegionProfileRegistry {
    private final Map<String, RegionProfile> profiles = new LinkedHashMap<>();

    public InMemoryRegionProfileRegistry register(RegionProfile profile) {
        if (profile == null || profile.getRegionId() == null) {
            throw new IllegalArgumentException("RegionProfile 和 regionId 不能为空");
        }
        profiles.put(profile.getRegionId(), profile);
        return this;
    }

    @Override
    public RegionProfile load(String regionId) {
        RegionProfile profile = profiles.get(regionId);
        if (profile == null) {
            throw new IllegalArgumentException("未配置地区: " + regionId);
        }
        return profile;
    }
}
