package com.example.gjjadapter.utils;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;

/** 无地区规则的基础格式实现，具体规则由 RegionProfile 参数决定。 */
public class DefaultFormatAdapter implements FormatAdapter {
    @Override
    public String formatDate(String value, String fromPattern, String toPattern) {
        if (value == null || value.trim().isEmpty() || fromPattern.equals(toPattern)) {
            return value;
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
        if ("major".equals(fromUnit) && "minor".equals(toUnit)) {
            return amount.movePointRight(2).setScale(0).toPlainString();
        }
        if ("minor".equals(fromUnit) && "major".equals(toUnit)) {
            return amount.movePointLeft(2).toPlainString();
        }
        throw new IllegalArgumentException("不支持的金额单位转换");
    }

    @Override
    public String formatTerm(String value, String fromUnit, String toUnit) {
        if (value == null || value.trim().isEmpty() || fromUnit.equals(toUnit)) {
            return value;
        }
        int term = Integer.parseInt(value);
        if ("year".equals(fromUnit) && "month".equals(toUnit)) {
            return String.valueOf(term * 12);
        }
        if ("month".equals(fromUnit) && "year".equals(toUnit)) {
            return String.valueOf(term / 12);
        }
        throw new IllegalArgumentException("不支持的期限单位转换");
    }
}
