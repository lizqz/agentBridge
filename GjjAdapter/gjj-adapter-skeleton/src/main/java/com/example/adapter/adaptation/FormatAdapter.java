package com.example.adapter.adaptation;

/**
 * 格式适配器 —— 日期(yyyy/MM/dd <-> yyyyMMdd)、金额(元/分)、期限(月 <-> 年+余月)等。
 * 适配 seam:随地区报文规范变。
 */
public interface FormatAdapter {
    String formatDate(String value, String fromPattern, String toPattern);
    String formatAmount(String value, String fromUnit, String toUnit);
    String formatTerm(String value, String fromUnit, String toUnit);
}
