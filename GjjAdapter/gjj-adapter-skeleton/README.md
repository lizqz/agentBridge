# 公积金冲还商业贷款前置适配工程

本目录已经在原七层骨架上生成接口文档对应的四笔具体交易：`ZJSZ001`、`ZJSZ002`、
`ZJSZ003`、`ZJSZ004`。原有 `entry/crypto/orchestration/business/adaptation/downstream/config`
分层和抽象保持不变，`example/` 仍作为骨架样例保留。

具体字段、码值、加密选择、业务桩和待确认协议项见 [MAPPING.md](MAPPING.md)。

## 本地编译与冒烟测试

工程主代码不依赖外部 UI 或 Web 框架，可直接用 JDK 8+ 编译：

```bash
mkdir -p target/test-classes
find src/main/java src/test/java -name '*.java' -print0 \
  | xargs -0 javac --release 8 -d target/test-classes
java -cp target/test-classes com.example.adapter.ZjszAdapterSmokeTest
```

测试覆盖四笔 HTTP 方法级路由、字段/码值/格式适配、MockBackend、JSON 编解码、
20 位流水号、数字信封编排和缺失密钥失败。生产启用加密前必须注入经批准的
`CryptoPrimitives` 实现以及 `RegionProfile` 公私钥配置。

## 生成实现

- `config/ZjszRegionProfileFactory`：四笔交易配置、字段映射、全部文档码表和格式规则。
- `config/ZjszAdapterConfiguration`：MessageCodec、四个 Manager/Interact、路由和 Mock 装配。
- `entry/ZjszGatewayController`：四个 HTTP 方法入口及 DATA 边界加解密。
- `zjsz001` 至 `zjsz004`：每笔 in/out DTO、Interact、Manager。
- `src/test/java/.../ZjszAdapterSmokeTest`：无测试框架依赖的可运行验证。

---

## 原骨架说明

这是一套**中性命名、空方法体、结构与算法保留**的公积金对接前置工程骨架。它有两个用途：

1. **行内通用前置工程的骨架**——每对接一个新的公积金中心，照它填一套具体工程；
2. **喂给 AI 的"标准写法"模板**——约束 AI 生成的代码长成这个样子，AI 生成不出来时，照模板也能拿到一套能跑能用的代码。

> ⚠️ **脱敏红线**：本骨架不含任何真实包名 / 类名 / 交易码 / 配置 key / 系统名 / 密钥。
> 使用与生成过程中**只用中性名**；真实标识（真实证件码值、真实交易码、真实密钥等）**不得写进要外带的产物**，密钥一律走配置/密钥管理，勿硬编码。

---

## 一、分层全景（一条链）

```
入口 entry                         报文进来
  GatewayController (HTTP)   ┐
  SocketGatewayServer(socket)┘  ← 两种入口可插拔
  TransactionRouter             ← 方法级路由 / 交易码分发，二选一
     │ 开关判断 → 解密 → String→DTO → 分发 → (业务) → 出向加密 → 返回
     ▼
加解密 crypto                      边界解密/加密点
  CryptoProvider (接口)           decrypt / encrypt / scheme
    ├ EnvelopeCryptoProvider      SM2 信封 + SM4（回单类）
    └ StaticSm4EcbCryptoProvider  SM4-ECB 静态密钥（查询类）
  CryptoPrimitives                SM2/SM4 原语（对标 EncryptUtil）
  CryptoConfig                    按地区/交易选 provider + 密钥 + 全局开关
     ▼
编排 orchestration                 impl 六件套（薄壳）
  AbstractInteractTemplate        日志→校验→前置→委托 manager→异常兜底→返回
     │ 唯一业务行：委托 manager
     ▼
业务 business                      manager 四段
  AbstractBizManager              校验→流水号→[下游适配器]→[业务黑盒桩]→[响应组装适配器]
  BizProcessor                    ★业务黑盒桩（地区无关，留桩人工写）
     │ 用到
     ▼
适配 adaptation                    ★适配 seam（随地区变，AI/配置生成落点）
  FieldMappingAdapter             字段映射（三段）
  CodeMappingAdapter              码值映射（每维度一张码表）
  FormatAdapter                   日期/金额/期限格式转换
  MessageCodec                    报文 String↔DTO（XML/JSON，UTF-8/GBK）
     │ 取数
     ▼
下游 downstream                    多源可插拔
  DownstreamClient (接口)
    ├ EsbDownstreamClient         下游 A：ESB/SOAP
    ├ PlatformDownstreamClient    下游 B：平台查询
    ├ SocketDownstreamClient      出向 TCP（长度头 + XML + GBK）
    └ MockBackend                 本地测试桩
     ▲
配置 config
  RegionProfile                   每地区一套：算法/编码/密钥/字段映射/码值映射/开关/下游地址
  RegionProfileRegistry           按 regionId 加载

example/                          一笔样例交易，演示"怎么接一笔交易"
  ExampleTxRequest / Response / Context
  ExampleTxInteractImpl           extends AbstractInteractTemplate（薄壳）
  ExampleTxManager                extends AbstractBizManager（适配 seam + 业务桩）
```

---

## 二、最关键的一条：适配代码 vs 业务代码

manager 里的代码切成两类，这条决定了 **AI 生成什么、什么留给人**：

| 类别 | 位置 | 特征 | 谁来写 |
|---|---|---|---|
| **适配代码** | `callDownstream` / `assembleResponse` + 各 Adapter | 字段映射、码值映射、格式转换、报文组装；**随地区/接口变** | **AI / 配置生成** |
| **业务代码** | `BizProcessor.process()` | 本息计算等纯业务；**与地区无关** | **人工写，留桩，勿由 AI 照抄** |

只有两个"适配 seam"承载生成逻辑；业务处理是黑盒桩。

---

## 三、两处可插拔（决定"通用"）

- **入口**：`GatewayController`（HTTP，一交易一端点，方法级路由）与 `SocketGatewayServer`（socket，长度头 + XML + GBK，配交易码分发）二选一或并存；共用下层。
- **加解密**：`CryptoProvider` 多实现（信封 / 静态 ECB / …），由 `CryptoConfig` 按地区+交易挑；同一工程可多套并存。

> 本骨架主体从"HTTP 入口 + 方法级路由"的工程抽象而来，socket 入口层为占位骨架。接第一个 socket 类中心时，把 `SocketGatewayServer` + `TransactionRouter` 的交易码分发这条路补实。

---

## 四、当作模板：接一个新中心怎么填

1. **入口**：选 HTTP 还是 socket；HTTP 按交易加端点，socket 配交易码分发。
2. **加解密**：按接口文档的加解密规范，选/配 `CryptoProvider`（信封 or 静态 ECB or 新增一个），密钥写进 `RegionProfile`（勿硬编码）。
3. **每笔交易**：仿 `example/`，建 in/out DTO + 一个 `XxxInteractImpl`（薄壳）+ 一个 `XxxManager`（填 `callDownstream`/`assembleResponse` 两个适配 seam）。
4. **适配规则**：字段映射、码值映射、格式转换按接口文档填进对应 Adapter / `RegionProfile`。
5. **业务桩**：`BizProcessor.process()` 留空，标 `TODO(人工业务)`，**不要让 AI 编业务逻辑**。
6. **下游**：按接口文档选 `DownstreamClient` 实现；本地先用 `MockBackend` 跑通。

---

## 五、目录

```
gjj-adapter-skeleton/
├─ pom.xml
├─ README.md
└─ src/main/java/com/example/adapter/
   ├─ entry/         入口 + 路由
   ├─ crypto/        加解密（可插拔多方案）
   ├─ orchestration/ impl 六件套模板
   ├─ business/      manager 四段模板 + 业务桩
   ├─ adaptation/    字段/码值/格式/编解码 适配器
   ├─ downstream/    多源下游 + Mock
   ├─ config/        地区档案
   └─ example/       一笔样例交易
```
