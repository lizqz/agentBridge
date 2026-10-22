package com.example.adapter.zjsz003;

import com.example.adapter.zjsz.AbstractZjszRequest;
import java.math.BigDecimal;

/** ZJSZ003 提取反馈请求 in-DTO。 */
public class Zjsz003Request extends AbstractZjszRequest {
    private String YWSQBH;
    private String XingMing;
    private String ZJLX;
    private String ZJHM;
    private String SYDKWYBH;
    private BigDecimal CHZE;
    private String YWSHJG;
    private String SHSBYY;
    private String ZJZZZT;
    private String ZZSBYY;
    private String ZJZZRQ;
    private String YHZJSLH;

    public String getYWSQBH() { return YWSQBH; }
    public void setYWSQBH(String value) { this.YWSQBH = value; }
    public String getXingMing() { return XingMing; }
    public void setXingMing(String value) { this.XingMing = value; }
    public String getZJLX() { return ZJLX; }
    public void setZJLX(String value) { this.ZJLX = value; }
    public String getZJHM() { return ZJHM; }
    public void setZJHM(String value) { this.ZJHM = value; }
    public String getSYDKWYBH() { return SYDKWYBH; }
    public void setSYDKWYBH(String value) { this.SYDKWYBH = value; }
    public BigDecimal getCHZE() { return CHZE; }
    public void setCHZE(BigDecimal value) { this.CHZE = value; }
    public String getYWSHJG() { return YWSHJG; }
    public void setYWSHJG(String value) { this.YWSHJG = value; }
    public String getSHSBYY() { return SHSBYY; }
    public void setSHSBYY(String value) { this.SHSBYY = value; }
    public String getZJZZZT() { return ZJZZZT; }
    public void setZJZZZT(String value) { this.ZJZZZT = value; }
    public String getZZSBYY() { return ZZSBYY; }
    public void setZZSBYY(String value) { this.ZZSBYY = value; }
    public String getZJZZRQ() { return ZJZZRQ; }
    public void setZJZZRQ(String value) { this.ZJZZRQ = value; }
    public String getYHZJSLH() { return YHZJSLH; }
    public void setYHZJSLH(String value) { this.YHZJSLH = value; }
}
