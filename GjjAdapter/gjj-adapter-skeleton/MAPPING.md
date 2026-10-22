# 公积金冲还商业贷款适配映射

## 入口与交易

接口文档规定报文为 JSON，并基于中心与银行现有专线通信；没有 socket
长度头、字符集帧或交易码分帧规则。因此本工程选择 HTTP 方法级入口，四个方法位于
`entry/ZjszGatewayController.java`。HTTP 动词与路径由部署方通过
`RegionProfile.endpointPath` 和目标 Web 框架注解配置。

| 交易 | 文档名称 | 生成文件 |
|---|---|---|
| ZJSZ001 | 业务办理前查询 | `Zjsz001Request`、`Zjsz001Response`、`Zjsz001InteractImpl`、`Zjsz001Manager` |
| ZJSZ002 | 冲还贷申请提交 | `Zjsz002Request`、`Zjsz002Response`、`Zjsz002InteractImpl`、`Zjsz002Manager` |
| ZJSZ003 | 接收提取反馈 | `Zjsz003Request`、`Zjsz003Response`、`Zjsz003InteractImpl`、`Zjsz003Manager` |
| ZJSZ004 | 接收冲还结果反馈 | `Zjsz004Request`、`Zjsz004Response`、`Zjsz004InteractImpl`、`Zjsz004Manager` |

四笔交易共用请求头 `ZXBH/YHBH/FSLSH/FSRQ/FSSJ/JYDM/LSMY/DATA`，共用响应头
`ZXBH/YHBH/FSLSH/JYDM/JYJG/JGMS`。所有 Manager 均把请求按配置映射为下游 JSON，
通过 `MockBackend` 调用，再按配置组装响应。

## 字段映射

- ZJSZ001 DATA：`XingMing/ZJLX/ZJHM/JKRXM/JKRZJLX/JKRZJHM/YZJKRGX/`
  `SYDKWYBH/FWZL/FWZJ/JKFFE/JKFFR/DKYE/DKZT/DKD/DKLX`；响应 DATA 为 `KCHJE`。
- ZJSZ002 DATA：`YWSQBH/XingMing/ZJLX/ZJHM/JKRXM/JKRZJLX/JKRZJHM/`
  `YZJKRGX/SYDKWYBH/FWZL/FWZJ/JKFFE/JKFFR/DKYE/DKZT/SQRSJ/FWJZMJ/`
  `DKD/CHZE/CHBJ/CHLX/HKLX/YHSKZHMC/YHSKZHHM/SKYHMC/SKYHLHH/SLQD/`
  `SQXY/SFZMWJ/GXZMWJ/DKLX`。
- ZJSZ003 DATA：`YWSQBH/XingMing/ZJLX/ZJHM/SYDKWYBH/CHZE/YWSHJG/`
  `SHSBYY/ZJZZZT/ZZSBYY/ZJZZRQ/YHZJSLH`。
- ZJSZ004 DATA：`YWSQBH/XingMing/ZJLX/ZJHM/SYDKWYBH/CHZE/CHJG/`
  `CHSBYY/CHSBZJLSH`。

接口文档没有提供行内下游对象或字段名，因此当前“接口 DTO -> Mock 下游”和
“Mock 下游 -> 接口响应”均为显式恒等映射。映射全部定义在
`config/ZjszRegionProfileFactory.java`，替换真实下游时只改该配置和对应 Adapter，
不改入口或业务模板。

## 码值与格式

`ZjszRegionProfileFactory` 收录文档全部码表：证件类型 19 条、银行 31 条、公积金中心
80 条（另保留机构代码到中心节点号映射）、行政区划 17 条。内联码值维度包括：
借款人关系、贷款状态、贷款类型、申请冲还类型、受理渠道、业务审核结果、资金转账状态、
冲还结果和交易结果。因真实下游码表未提供，目前均为受约束的恒等映射；未知码会拒绝，
不会静默透传。

日期按 `yyyyMMdd`、时间按 `HHmmss`、金额按元处理。`FWJZMJ` 按文档 `Char(8)` 保留为
String；`Number(18,2)` 使用 `BigDecimal`；附件字段按 Base64 字符串透传。
发送流水号使用文档规则“5 位节点号 + yyMMdd + 9 位顺序号”，节点号来自
`RegionProfile`。`YWSQBH` 规则仅保存在配置中，入向报文已携带该字段，未擅自重生成。

## 加解密

四笔交易均配置为 `ENVELOPE_SM2_SM4`：

- 每次请求使用 128 bit SM4 临时密钥，密钥为 Base64 文本。
- DATA 明文字符集为 UTF-8，采用 `SM4/ECB/PKCS5Padding`，密文为 Base64。
- 临时密钥由 SM2 公钥加密；公私钥和 SM2 密文均为十六进制，密文顺序为 C1C2C3。
- 文档嵌入示例库版本为 Bouncy Castle 1.58。
- `ZJSZ001` 响应含加密 DATA 但没有新的 LSMY，工程按请求会话密钥加密响应 DATA，
  不在响应中生成或返回新密钥。

公钥、私钥只允许作为 `ZjszRegionProfileFactory.create(...)` 参数注入；源码不包含密钥值。
具体国密库通过 `CryptoPrimitives` 接入，`CryptoProvider` 接口未改动。

## 业务桩

四个 Manager 的 `bizProcessor()` 都是空处理器，唯一内容为 `// TODO(人工业务)`。
文档在 ZJSZ001 响应备注中列出的资格、在途业务、账户状态和金额类判断均未生成。

## 待确认与未覆盖项

1. 文档未给 HTTP 方法、URI、Content-Type 细节、HTTP 状态码策略、超时、重试、认证头、
   生产地址和测试地址；这些必须在联调前由双方确认并配置。
2. 文档未给真实行内下游接口、字段结构和目标码表，因此当前使用可配置 `MockBackend`
   与恒等映射，不能视为生产下游实现。
3. 文档只给国密 Java 示例及 Bouncy Castle 1.58 附件，没有给目标工程实际
   `CryptoPrimitives` 实现、Provider 注册方式或已批准依赖坐标；生产接入仍需绑定行内国密库。
4. ZJSZ001 响应未显式文字说明会话密钥复用。响应表没有 LSMY，嵌入示例使用请求临时密钥
   解密返回值，工程据此实现复用；仍需与对端书面确认。
5. `JYDM` 声明为 `Char(6)`，但 `ZJSZ001` 至 `ZJSZ004` 均为 7 个字符；当前不做长度截断。
6. `LSMY` 声明为 `Char(60)`，与 C1C2C3 十六进制 SM2 密文的预期长度不一致；当前使用
   String 完整保存，不做 60 字符截断。
7. `YWSQBH` 声明为 `Char(32)`，但给出的“02+6+8+8”规则和样例均为 24 位；当前保留入参，
   不做长度补齐。
8. `JKFFR` 备注写作 `YYYYMMDD`。工程按日历年语义规范化为 `yyyyMMdd`，避免 Java
   `YYYY` 周年格式导致跨年日期错误。
9. 文档要求身份证统一为 18 位且 `X` 大写，但未说明 15 位号码世纪规则和校验位转换责任。
   当前不改写证件号码，须在联调前明确由调用方还是前置负责。
10. 文档对四笔接口的提供方方向并不相同，部署在哪一侧、反向调用的网络边界及回调鉴权
    需由项目架构确认；本工程按要求为四笔都提供了可绑定的 HTTP 方法。
