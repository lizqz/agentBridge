package com.example.adapter.adaptation;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;

/** 文档指定的日期/金额/期限格式转换默认实现。 */
public class DefaultFormatAdapter implements FormatAdapter {
    @Override
    public String formatDate(String value, String fromPattern, String toPattern) {
        if (value == null || value.trim().isEmpty() || fromPattern.equals(toPattern)) {
            return value;
        }
        if (fromPattern.contains("H") && !fromPattern.contains("y")) {
            return LocalTime.parse(value, DateTimeFormatter.ofPattern(fromPattern))
                    .format(DateTimeFormatter.ofPattern(toPattern));
        }
        if (fromPattern.contains("H")) {
            return LocalDateTime.parse(value, DateTimeFormatter.ofPattern(fromPattern))
                    .format(DateTimeFormatter.ofPattern(toPattern));
        }
        return LocalDate.parse(value, DateTimeFormatter.ofPattern(fromPattern))
                .format(DateTimeFormatter.ofPattern(toPattern));
    }

    @Override
    public String formatAmount(String value, String fromUnit, String toUnit) {
        if (value == null || value.trim().isEmpty() || fromUnit.equals(toUnit)) {
            return value;
        }
        BigDecimal amount = new BigDecimal(value);
        if ("元".equals(fromUnit) && "分".equals(toUnit)) {
            return amount.movePointRight(2).setScale(0).toPlainString();
        }
        if ("分".equals(fromUnit) && "元".equals(toUnit)) {
            return amount.movePointLeft(2).toPlainString();
        }
        throw new IllegalArgumentException("不支持的金额单位: " + fromUnit + " -> " + toUnit);
    }

    @Override
    public String formatTerm(String value, String fromUnit, String toUnit) {
        if (value == null || value.trim().isEmpty() || fromUnit.equals(toUnit)) {
            return value;
        }
        int term = Integer.parseInt(value);
        if ("年".equals(fromUnit) && "月".equals(toUnit)) {
            return String.valueOf(term * 12);
        }
        if ("月".equals(fromUnit) && "年".equals(toUnit)) {
            return String.valueOf(term / 12);
        }
        throw new IllegalArgumentException("不支持的期限单位: " + fromUnit + " -> " + toUnit);
    }
}
