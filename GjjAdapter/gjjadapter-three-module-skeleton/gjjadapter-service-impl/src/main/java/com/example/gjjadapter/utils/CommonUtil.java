package com.example.gjjadapter.utils;

/** 无业务含义的通用工具。 */
public final class CommonUtil {
    private CommonUtil() {
    }

    public static boolean isBlank(String value) {
        return value == null || value.trim().isEmpty();
    }
}
