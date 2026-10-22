package com.example.adapter.zjsz;

import com.example.adapter.crypto.EncryptedDataRequest;

/** ZJSZ 四笔交易共用的请求报文头。 */
public abstract class AbstractZjszRequest implements EncryptedDataRequest {
    private String ZXBH;   // 中心编号, Char(15), 必填
    private String YHBH;   // 银行编号, Char(6), 必填
    private String FSLSH;  // 发送流水号, Char(20), 必填
    private String FSRQ;   // 发送日期, yyyyMMdd, 必填
    private String FSSJ;   // 发送时间, HHmmss, 必填
    private String JYDM;   // 交易代码, Char(6), 必填
    private String LSMY;   // SM2 加密后的临时密钥, 必填
    private String DATA;   // SM4-ECB 加密后的业务体, 必填

    public String getZXBH() { return ZXBH; }
    public void setZXBH(String ZXBH) { this.ZXBH = ZXBH; }
    public String getYHBH() { return YHBH; }
    public void setYHBH(String YHBH) { this.YHBH = YHBH; }
    public String getFSLSH() { return FSLSH; }
    public void setFSLSH(String FSLSH) { this.FSLSH = FSLSH; }
    public String getFSRQ() { return FSRQ; }
    public void setFSRQ(String FSRQ) { this.FSRQ = FSRQ; }
    public String getFSSJ() { return FSSJ; }
    public void setFSSJ(String FSSJ) { this.FSSJ = FSSJ; }
    public String getJYDM() { return JYDM; }
    public void setJYDM(String JYDM) { this.JYDM = JYDM; }
    @Override public String getLSMY() { return LSMY; }
    public void setLSMY(String LSMY) { this.LSMY = LSMY; }
    @Override public String getDATA() { return DATA; }
    public void setDATA(String DATA) { this.DATA = DATA; }
}
