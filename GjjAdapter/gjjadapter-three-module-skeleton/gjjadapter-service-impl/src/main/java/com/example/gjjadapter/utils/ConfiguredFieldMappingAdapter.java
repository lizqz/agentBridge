package com.example.gjjadapter.utils;

import java.lang.reflect.Field;
import java.util.Map;

/** 仅按注入规则复制字段，不内置地区字段名。 */
public class ConfiguredFieldMappingAdapter implements FieldMappingAdapter {
    private final Map<String, String> mappings;

    public ConfiguredFieldMappingAdapter(Map<String, String> mappings) {
        this.mappings = mappings;
    }

    @Override
    public void map(Object source, Object target) {
        if (source == null || target == null) {
            throw new IllegalArgumentException("字段映射 source/target 不能为空");
        }
        for (Map.Entry<String, String> mapping : mappings.entrySet()) {
            write(target, mapping.getValue(), read(source, mapping.getKey()));
        }
    }

    private Object read(Object source, String name) {
        if (source instanceof Map) {
            return ((Map<?, ?>) source).get(name);
        }
        Field field = findField(source.getClass(), name);
        try {
            field.setAccessible(true);
            return field.get(source);
        } catch (IllegalAccessException error) {
            throw new IllegalStateException("无法读取字段 " + name, error);
        }
    }

    @SuppressWarnings("unchecked")
    private void write(Object target, String name, Object value) {
        if (target instanceof Map) {
            ((Map<String, Object>) target).put(name, value);
            return;
        }
        Field field = findField(target.getClass(), name);
        try {
            field.setAccessible(true);
            field.set(target, value);
        } catch (IllegalAccessException error) {
            throw new IllegalStateException("无法写入字段 " + name, error);
        }
    }

    private Field findField(Class<?> type, String name) {
        Class<?> current = type;
        while (current != null && current != Object.class) {
            try {
                return current.getDeclaredField(name);
            } catch (NoSuchFieldException ignored) {
                current = current.getSuperclass();
            }
        }
        throw new IllegalArgumentException(type.getName() + " 不存在字段 " + name);
    }
}
