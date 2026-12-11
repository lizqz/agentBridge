package ${package};

import ${region_profile_class};

/** 由生成器写入的加解密方案引导。从 IR cryptography.policies 硬编码。 */
public final class GeneratedCryptoBootstrap {
    private GeneratedCryptoBootstrap() {
    }

    /** 将 IR 中的 schemeId 与算法参数写入 RegionProfile，运行时供 CryptoConfig 查找。 */
    public static void initialize(RegionProfile profile) {
${scheme_registrations}
    }
}
