package com.example.adapter.zjsz004;

import com.example.adapter.zjsz.AbstractZjszRequest;
import java.math.BigDecimal;

/** ZJSZ004 冲还结果反馈请求 in-DTO。 */
public class Zjsz004Request extends AbstractZjszRequest {
    private String YWSQBH;
    private String XingMing;
    private String ZJLX;
    private String ZJHM;
    private String SYDKWYBH;
    private BigDecimal CHZE;
    private String CHJG;
    private String CHSBYY;
    private String CHSBZJLSH;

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
    public String getCHJG() { return CHJG; }
    public void setCHJG(String value) { this.CHJG = value; }
    public String getCHSBYY() { return CHSBYY; }
    public void setCHSBYY(String value) { this.CHSBYY = value; }
    public String getCHSBZJLSH() { return CHSBZJLSH; }
    public void setCHSBZJLSH(String value) { this.CHSBZJLSH = value; }
}
