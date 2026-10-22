# 示例接口说明

本文档是脱敏、虚构的接口样例，不代表任何真实机构或系统。

## 交易清单

- 交易码：`TX_A`
- 交易名称：`示例信息查询`
- 入口类型：`HTTP`

## TX_A 请求字段

字段格式依次为：字段名称 | 中文描述 | 文档数据类型 | 是否必填 | 备注或线索。

- `requestSerialNo` | 请求流水号 | `Char(32)` | true | 由调用方提供，用于请求响应关联
- `requestDate` | 请求日期 | `Char(8)` | true | 格式 `yyyyMMdd`
- `referenceNo` | 示例业务引用号 | `Char(32)` | true | 无备注
- `categoryCode` | 示例类别码 | `Char(2)` | true | 码值维度 `CATEGORY_TYPE`

## TX_A 响应字段

- `requestSerialNo` | 请求流水号 | `Char(32)` | true | 无备注
- `responseCode` | 响应状态码 | `Char(16)` | true | 无备注
- `responseMessage` | 响应说明 | `Char(128)` | true | 无备注
- `resultValue` | 示例查询结果 | `Char(64)` | false | 下游返回后仅做字段映射，不在 IR 中定义业务计算

## 码值表

### 示例类别源码集

- codeSetId：`CATEGORY_SOURCE`
- dimensionName：`CATEGORY_TYPE`
- dimensionDescription：`示例类别源码集`
- codeSetRole：`SOURCE`
- scope：`TRANSACTION`
- 适用交易：`TX_A`
- 码值：`A` 表示 `示例类别甲`；`B` 表示 `示例类别乙`

### 示例类别目标码集

- codeSetId：`CATEGORY_TARGET`
- dimensionName：`CATEGORY_TYPE`
- dimensionDescription：`示例类别目标码集`
- codeSetRole：`TARGET`
- scope：`TRANSACTION`
- 适用交易：`TX_A`
- 码值：`01` 表示 `示例类别甲`；`02` 表示 `示例类别乙`

## 加解密约束

- 全局开关配置引用：referenceType=`CONFIG_ITEM`，referenceName=`adapter.crypto.global-enabled`
- `TX_A` 的方案标识：`ENVELOPE_SM2_SM4`
- 交易开关配置引用：referenceType=`CONFIG_ITEM`，referenceName=`adapter.region.crypto-enabled`
- 密钥传输算法：`SM2`
- 报文加密算法：`SM4`
- 分组模式：`ECB`
- 签名算法：`NONE`
- 密文编码：`BASE64`
- 对端公钥只登记配置引用：purpose=`PEER_PUBLIC_KEY`，referenceType=`CONFIG_ITEM`，referenceName=`adapter.region.crypto.peer-public-key`
- 本方私钥只登记配置引用：purpose=`SELF_PRIVATE_KEY`，referenceType=`CONFIG_ITEM`，referenceName=`adapter.region.crypto.self-private-key`
- 会话密钥策略：perMessage=true，lengthBytes=16
- 本文档不提供任何密钥、公钥、私钥或令牌的实际值。

## 通讯与入口

- communicationId：`HTTP_EXAMPLE`
- 适用交易：`TX_A`
- entryType：`HTTP`
- messageFormat：`JSON`
- characterEncoding：`UTF-8`
- routingStrategy：`METHOD_LEVEL`
- HTTP method：`POST`
- endpointPath：`/api/example-query`
- contentType：`application/json`
