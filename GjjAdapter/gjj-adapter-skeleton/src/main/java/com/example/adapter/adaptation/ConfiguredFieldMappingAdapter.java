package com.example.adapter.adaptation;

import java.lang.reflect.Field;
import java.math.BigDecimal;
import java.util.Map;

/** 按 RegionProfile 中的源字段 -> 目标字段规则复制值。 */
public class ConfiguredFieldMappingAdapter implements FieldMappingAdapter {
    private final Map<String, String> mappings;

    public ConfiguredFieldMappingAdapter(Map<String, String> mappings) {
        this.mappings = mappings;
    }

    @Override
    public void map(Object source, Object target) {
        if (source == null || target == null) {
            throw new IllegalArgumentException("字段映射的 source/target 不能为 null");
        }
        for (Map.Entry<String, String> mapping : mappings.entrySet()) {
            Object value = read(source, mapping.getKey());
            write(target, mapping.getValue(), value);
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
        } catch (IllegalAccessException e) {
            throw new IllegalStateException("无法读取字段 " + name, e);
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
            field.set(target, convert(value, field.getType()));
        } catch (IllegalAccessException e) {
            throw new IllegalStateException("无法写入字段 " + name, e);
        }
    }

    private Object convert(Object value, Class<?> targetType) {
        if (value == null || targetType.isInstance(value)) {
            return value;
        }
        if (targetType == String.class) {
            return String.valueOf(value);
        }
        if (targetType == BigDecimal.class) {
            return new BigDecimal(String.valueOf(value));
        }
        throw new IllegalArgumentException(
                "字段值 " + value + " 无法转换为 " + targetType.getName());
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
