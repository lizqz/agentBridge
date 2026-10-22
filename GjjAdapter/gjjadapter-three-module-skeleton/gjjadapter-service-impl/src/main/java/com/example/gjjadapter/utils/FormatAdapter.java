package com.example.gjjadapter.utils;

/** 日期、金额和期限格式适配接口。 */
public interface FormatAdapter {
    String formatDate(String value, String fromPattern, String toPattern);
    String formatAmount(String value, String fromUnit, String toUnit);
    String formatTerm(String value, String fromUnit, String toUnit);
}
