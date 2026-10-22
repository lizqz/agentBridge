package com.example.adapter.zjsz;

/** ZJSZ 四笔交易共用的应答报文头。 */
public abstract class AbstractZjszResponse {
    private String ZXBH;   // 中心编号, Char(15), 必填
    private String YHBH;   // 银行编号, Char(6), 必填
    private String FSLSH;  // 发送流水号, Char(20), 必填
    private String JYDM;   // 交易代码, Char(6), 必填
    private String JYJG;   // 0000-成功, 9999-失败
    private String JGMS;   // 结果描述, 失败时必填

    public String getZXBH() { return ZXBH; }
    public void setZXBH(String ZXBH) { this.ZXBH = ZXBH; }
    public String getYHBH() { return YHBH; }
    public void setYHBH(String YHBH) { this.YHBH = YHBH; }
    public String getFSLSH() { return FSLSH; }
    public void setFSLSH(String FSLSH) { this.FSLSH = FSLSH; }
    public String getJYDM() { return JYDM; }
    public void setJYDM(String JYDM) { this.JYDM = JYDM; }
    public String getJYJG() { return JYJG; }
    public void setJYJG(String JYJG) { this.JYJG = JYJG; }
    public String getJGMS() { return JGMS; }
    public void setJGMS(String JGMS) { this.JGMS = JGMS; }
}
