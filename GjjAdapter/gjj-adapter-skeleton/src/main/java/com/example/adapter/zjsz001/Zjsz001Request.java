package com.example.adapter.zjsz001;

import com.example.adapter.zjsz.AbstractZjszRequest;
import java.math.BigDecimal;

/** ZJSZ001 业务办理前查询请求 in-DTO。 */
public class Zjsz001Request extends AbstractZjszRequest {
    private String XingMing;  // 申请人姓名, Char(120), 必填
    private String ZJLX;      // 证件类型, Char(2), 必填
    private String ZJHM;      // 证件号码, Char(30), 必填
    private String JKRXM;     // 借款人姓名, Char(120), 必填
    private String JKRZJLX;   // 借款人证件类型, Char(2), 必填
    private String JKRZJHM;   // 借款人证件号码, Char(30), 必填
    private String YZJKRGX;   // 与主借款人关系, Char(2), 可选
    private String SYDKWYBH;  // 商业贷款唯一编号, Char(60), 必填
    private String FWZL;      // 房屋坐落, Char(255), 必填
    private BigDecimal FWZJ;  // 房屋总价, Number(18,2), 必填
    private BigDecimal JKFFE; // 借款发放额, Number(18,2), 必填
    private String JKFFR;     // 借款发放日期, YYYYMMDD, 必填
    private BigDecimal DKYE;  // 贷款余额, Number(18,2), 必填
    private String DKZT;      // 贷款状态, Char(2), 必填
    private String DKD;       // 贷款地, Char(6), 必填
    private String DKLX;      // 贷款类型, Char(2), 必填

    public String getXingMing() { return XingMing; }
    public void setXingMing(String value) { this.XingMing = value; }
    public String getZJLX() { return ZJLX; }
    public void setZJLX(String value) { this.ZJLX = value; }
    public String getZJHM() { return ZJHM; }
    public void setZJHM(String value) { this.ZJHM = value; }
    public String getJKRXM() { return JKRXM; }
    public void setJKRXM(String value) { this.JKRXM = value; }
    public String getJKRZJLX() { return JKRZJLX; }
    public void setJKRZJLX(String value) { this.JKRZJLX = value; }
    public String getJKRZJHM() { return JKRZJHM; }
    public void setJKRZJHM(String value) { this.JKRZJHM = value; }
    public String getYZJKRGX() { return YZJKRGX; }
    public void setYZJKRGX(String value) { this.YZJKRGX = value; }
    public String getSYDKWYBH() { return SYDKWYBH; }
    public void setSYDKWYBH(String value) { this.SYDKWYBH = value; }
    public String getFWZL() { return FWZL; }
    public void setFWZL(String value) { this.FWZL = value; }
    public BigDecimal getFWZJ() { return FWZJ; }
    public void setFWZJ(BigDecimal value) { this.FWZJ = value; }
    public BigDecimal getJKFFE() { return JKFFE; }
    public void setJKFFE(BigDecimal value) { this.JKFFE = value; }
    public String getJKFFR() { return JKFFR; }
    public void setJKFFR(String value) { this.JKFFR = value; }
    public BigDecimal getDKYE() { return DKYE; }
    public void setDKYE(BigDecimal value) { this.DKYE = value; }
    public String getDKZT() { return DKZT; }
    public void setDKZT(String value) { this.DKZT = value; }
    public String getDKD() { return DKD; }
    public void setDKD(String value) { this.DKD = value; }
    public String getDKLX() { return DKLX; }
    public void setDKLX(String value) { this.DKLX = value; }
}
