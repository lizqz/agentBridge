package com.example.adapter.zjsz001;

import com.example.adapter.zjsz.AbstractZjszResponse;
import java.math.BigDecimal;

/** ZJSZ001 业务办理前查询应答 out-DTO。 */
public class Zjsz001Response extends AbstractZjszResponse {
    private String DATA;       // 加密后的应答业务体
    private BigDecimal KCHJE;  // 可冲还金额, Number(18,2), 必填

    public String getDATA() { return DATA; }
    public void setDATA(String DATA) { this.DATA = DATA; }
    public BigDecimal getKCHJE() { return KCHJE; }
    public void setKCHJE(BigDecimal KCHJE) { this.KCHJE = KCHJE; }
}
