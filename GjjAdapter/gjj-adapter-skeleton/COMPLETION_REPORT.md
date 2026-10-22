# 公积金冲还商业贷款前置工程生成完成情况说明

## 1. 项目概述

本次工作以 `gjj-adapter-skeleton` 行内通用前置工程骨架为固定模板，依据
《公积金冲还商业贷款接口文档(4)》生成具体适配工程代码。

实现过程中保留了原有七层结构：

`entry / crypto / orchestration / business / adaptation / downstream / config`

未重新设计骨架接口，未改变核心分层职责，未生成任何资格判断、金额计算等人工业务逻辑。

## 2. 完成结论

接口文档中四笔交易的前置适配代码已经生成并通过本地 Java 8 编译和冒烟测试，当前工程具备：

- 接收并解析四笔 JSON 请求；
- 按交易代码完成方法级路由；
- 对请求 DATA 执行 SM2 + SM4 数字信封解密编排；
- 按配置执行字段映射、码值映射和格式转换；
- 调用可配置的 `MockBackend`；
- 组装四笔交易响应；
- 对 ZJSZ001 响应 DATA 执行加密；
- 在不启用加密时支持本地明文联调；
- 对缺失密钥、未知码值和错误交易路由进行失败处理。

当前成果属于“具体前置工程代码及可运行验证版本”。生产接入仍需补齐真实 HTTP 配置、
真实下游接口和行内国密原语实现，相关缺口已明确记录，没有静默跳过。

## 3. 已生成交易

| 交易代码 | 交易名称 | 请求 DTO | 响应 DTO | Interact | Manager |
|---|---|---|---|---|---|
| ZJSZ001 | 业务办理前查询 | `Zjsz001Request` | `Zjsz001Response` | `Zjsz001InteractImpl` | `Zjsz001Manager` |
| ZJSZ002 | 冲还贷申请提交 | `Zjsz002Request` | `Zjsz002Response` | `Zjsz002InteractImpl` | `Zjsz002Manager` |
| ZJSZ003 | 接收提取反馈 | `Zjsz003Request` | `Zjsz003Response` | `Zjsz003InteractImpl` | `Zjsz003Manager` |
| ZJSZ004 | 接收冲还结果反馈 | `Zjsz004Request` | `Zjsz004Response` | `Zjsz004InteractImpl` | `Zjsz004Manager` |

四笔交易均已形成完整的“请求 DTO + 响应 DTO + 薄 Interact + Manager”结构。

## 4. 七层落地情况

### 4.1 entry 入口层

- 新增 `ZjszGatewayController`，提供 `zjsz001` 至 `zjsz004` 四个方法级入口；
- 新增 `ConfiguredTransactionRouter`，完成交易代码到 Interact 的类型安全路由；
- 新增 `HttpEndpointResult`，承载响应体和可选密钥扩展字段；
- 根据文档 JSON 报文特征选择 HTTP 入口，未启用 socket 入口；
- HTTP 动词和具体路径未在文档中定义，因此保留为部署配置。

### 4.2 crypto 加解密层

- 四笔交易统一选择现有 `EnvelopeCryptoProvider`；
- 加密方案为 SM2 数字信封 + SM4 业务载荷；
- 增加使用请求临时密钥加密 ZJSZ001 响应 DATA 的能力；
- 保持 `CryptoProvider` 接口不变；
- 公钥、私钥只通过 `RegionProfile` 注入，源码没有硬编码密钥值。

### 4.3 orchestration 编排层

- 四个 `XxxInteractImpl` 均继承 `AbstractInteractTemplate`；
- 正常路径只负责调用对应 Manager；
- 异常路径统一返回配置中的失败码并回填公共响应头；
- 未在 Interact 中加入业务判断。

### 4.4 business 业务层

- 四个 Manager 均继承 `AbstractBizManager`；
- `callDownstream` 已实现请求字段映射、码值映射、格式转换、JSON 编码和 Mock 调用；
- `assembleResponse` 已实现公共响应头、下游结果和响应 DATA 的组装；
- 每个 `bizProcessor()` 均为空处理器，只保留 `// TODO(人工业务)`；
- 未生成本息计算、资格判断、账户状态判断等业务逻辑。

### 4.5 adaptation 适配层

- 使用 `ConfiguredFieldMappingAdapter` 执行配置化字段映射；
- 使用 `ConfiguredCodeMappingAdapter` 执行受约束的码值映射；
- 使用 `DefaultFormatAdapter` 处理日期、时间和金额格式；
- 使用 `SimpleJsonMessageCodec` 完成 JSON 与 DTO/Map 的双向转换。

### 4.6 downstream 下游层

- 当前使用 `MockBackend` 代替真实行内下游；
- 每笔交易可单独配置 Mock 响应；
- 下游请求已编码为 JSON，便于后续替换为真实 `DownstreamClient`；
- 未虚构真实下游地址、接口名称或内部字段。

### 4.7 config 配置层

- 新增 `ZjszRegionProfileFactory`；
- 收口四笔交易的加密方案、字段映射、码值、格式、节点号、端点路径和下游地址；
- 新增 `ZjszAdapterConfiguration`，统一装配 Codec、Manager、Interact、Router 和 MockBackend；
- 成功码、失败码不再散落于交易实现中。

## 5. 字段与码值覆盖情况

已将 DOCX 表 2 至表 9 的四笔请求/响应字段全部映射到 DTO，保留原始字段大小写，
包括文档中的特殊字段名 `XingMing`。

已录入 DOCX 全部正式码表：

| 码表 | 条数 |
|---|---:|
| 证件类型 | 19 |
| 银行编码 | 31 |
| 公积金中心 | 80 |
| 行政区划 | 17 |

同时录入了借款人关系、贷款状态、贷款类型、申请冲还类型、受理渠道、审核结果、
转账状态、冲还结果和交易结果等内联码值。

由于文档没有提供真实行内下游码表，当前配置采用“校验后恒等映射”：文档内有码值正常通过，
未知码值直接拒绝，不进行猜测或静默透传。

## 6. 加解密实现说明

根据接口文档及其嵌入示例，当前配置参数如下：

- 每次请求生成 128 bit SM4 临时密钥；
- 临时密钥使用 Base64 文本表示；
- DATA 使用 `SM4/ECB/PKCS5Padding`；
- DATA 明文字符集为 UTF-8；
- SM4 密文使用 Base64；
- SM2 公私钥使用十六进制；
- SM2 密文使用十六进制 C1C2C3 排列；
- 文档嵌入的参考库版本为 Bouncy Castle 1.58。

ZJSZ001 响应包含加密 DATA，但响应报文没有新的 LSMY。工程依据响应结构和嵌入示例，
使用请求临时密钥加密响应 DATA。该规则已经实现，同时仍列为联调前需要书面确认的事项。

生产环境中的具体 SM2/SM4 原语通过 `CryptoPrimitives` 注入。本次没有复制文档附件中的
示例密钥，也没有将任何真实密钥写入源码。

## 7. 自动化验证结果

本次新增 `ZjszAdapterSmokeTest`，不依赖 JUnit，可直接通过 `main` 方法运行。

已完成以下验证：

1. 使用 `javac --release 8 -Xlint:all` 编译全部主代码和测试代码，结果通过且无警告；
2. ZJSZ001 至 ZJSZ004 四笔明文入口全部通过；
3. ZJSZ001 至 ZJSZ004 四笔加密请求入口全部通过；
4. ZJSZ001 加密响应 DATA 及请求会话密钥复用通过；
5. JSON 与 DTO 往返转换通过；
6. 20 位发送流水号生成规则通过；
7. 未知码值拒绝测试通过；
8. 加密开启但缺少配置密钥时的失败测试通过；
9. DTO 字段与 DOCX 表 2 至表 9 逐字段自动比对通过；
10. 四张码表与 DOCX 表 10 至表 13 逐行自动比对通过；
11. 四个 Manager 均只存在一个 `TODO(人工业务)`；
12. 主源码密钥材料扫描通过，未发现硬编码密钥。

运行命令：

```bash
mkdir -p target/test-classes
find src/main/java src/test/java -name '*.java' -print0 \
  | xargs -0 javac --release 8 -Xlint:all -d target/test-classes
java -cp target/test-classes com.example.adapter.ZjszAdapterSmokeTest
```

预期输出：

```text
ZJSZ adapter smoke tests: PASS
```

## 8. 明确未生成的内容

按照任务边界，本次没有生成以下内容：

- 客户业务资格判断；
- 可冲还金额计算；
- 本金、利息或贷款余额计算；
- 公积金账户状态判断；
- 在途业务判断；
- 申请重复性判断；
- 其他需要人工确认的业务规则。

以上内容均应由业务开发人员在四个 Manager 的 `TODO(人工业务)` 位置实现。

## 9. 上线前待确认事项

1. HTTP 方法、URI、Content-Type、状态码策略、超时、重试和认证方式；
2. 生产及测试网络地址；
3. 四笔交易分别部署在哪一方以及回调网络边界；
4. 真实行内下游接口、字段结构和目标码表；
5. 行内批准使用的国密库及 `CryptoPrimitives` 具体实现；
6. ZJSZ001 响应是否明确复用请求临时密钥；
7. 文档 `JYDM Char(6)` 与七位交易码之间的矛盾；
8. 文档 `LSMY Char(60)` 与 SM2 C1C2C3 十六进制密文长度之间的矛盾；
9. 文档 `YWSQBH Char(32)` 与 24 位生成规则及样例之间的矛盾；
10. 15 位身份证转 18 位的责任方、世纪规则和校验位规则。

详细技术说明见 `MAPPING.md`。

## 10. 交付文件索引

- `README.md`：工程使用、编译和测试说明；
- `MAPPING.md`：逐交易映射、加密选择及协议缺口；
- `COMPLETION_REPORT.md`：本完成情况说明；
- `src/main/java/com/example/adapter/config/ZjszRegionProfileFactory.java`：地区配置；
- `src/main/java/com/example/adapter/config/ZjszAdapterConfiguration.java`：组件装配；
- `src/main/java/com/example/adapter/entry/ZjszGatewayController.java`：HTTP 入口；
- `src/main/java/com/example/adapter/zjsz001` 至 `zjsz004`：四笔交易代码；
- `src/test/java/com/example/adapter/ZjszAdapterSmokeTest.java`：自动化冒烟测试。

## 11. 总结

本次已经完成从外部接口文档到七层前置工程代码的生成、配置收口和本地运行验证。
代码保持原骨架结构，四笔交易链路完整，文档字段和码值覆盖完整，业务逻辑严格留桩，
密钥未硬编码。进入生产联调前，需要由项目组补齐真实网络、下游和国密原语配置，
并确认文档中已列出的协议矛盾。
