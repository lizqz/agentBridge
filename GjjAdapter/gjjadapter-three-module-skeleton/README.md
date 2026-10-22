# GJJ Adapter Three-Module Skeleton

通用、脱敏的公积金对接前置工程骨架。工程使用中性包名
`com.example.gjjadapter`，以 `ExampleQuery` / `TX_A` 展示一笔查询交易的结构，
不包含真实机构、系统、交易码、地址、表名或密钥。

## 模块职责

| 模块 | 职责 | 约束 |
| --- | --- | --- |
| `gjjadapter-service-api` | 服务接口、公共报文头、请求和响应 DTO | 只定义契约，不放实现逻辑 |
| `gjjadapter-db` | MyBatis Mapper、XML、数据库实体和生成器占位 | 不虚构真实表结构或 SQL |
| `gjjadapter-service-impl` | 入口、路由、编排、适配、加解密、下游和装配 | 业务规则只保留人工桩 |

`ExampleQuery` 默认不落库。DB 模块仅证明三模块结构和持久层扩展位置，确认交易确有持久化要求后再补充 Mapper SQL。

## 样例处理链

```text
HTTP controller / Socket gateway
  -> RegionProfile 开关判断
  -> controller 边界解密（关闭时明文直通）
  -> JSON/XML MessageCodec 解码为 DTO
  -> 方法级路由 / Socket 交易码路由 / controller 直连 manager 旁路
  -> AbstractInteractTemplate 六件套薄壳
  -> ExampleQueryManager
       1. 统一校验并生成流水
       2. 字段、码值、格式适配后调用 MockBackend
       3. bizProcessor 业务黑盒桩
       4. 响应字段适配和组装
  -> MessageCodec 编码
  -> controller 可选出向加密
  -> 返回
```

`AbstractInteractTemplate` 固化出入参日志、统一参数校验、可复用前置处理、manager 委托、异常与错误码映射和返回。`AbstractBizManager` 固化校验/流水、下游取数、业务处理和响应组装四段流程。

## 适配代码与业务代码

适配代码位于 `manager` 的 `callDownstream`、`assembleResponse` 以及 `utils`、`constent` 中，包括：

- 字段名映射。
- 码值映射。
- 日期、金额和期限格式转换。
- JSON/XML 报文编解码。
- 加解密方案选择。
- ESB/SOAP/Socket 下游协议适配。

这些内容随地区变化，可以依据接口文档生成或配置。

业务代码只允许放在具体 manager 的 `bizProcessor` 中。样例方法保持为空，只包含 `// TODO(人工业务)`，不得根据字段名称猜测或生成本息计算、资格判断、账户状态判断等规则。

## 地区配置

以下变化项统一收敛到 `RegionProfile`，上层入口和编排代码不随地区修改：

- 全局及地区加解密开关、按交易选择的加密方案。
- 对端公钥、本方私钥和静态 SM4 key。
- UTF-8/GBK 字符集和 JSON/XML 报文格式。
- 请求、响应字段映射和码值表。
- 日期等格式规则。
- 下游地址及其他扩展配置。

密钥只能由配置中心加载后注入 `RegionProfile`。源码和资源文件不得保存真实密钥。

## 加解密扩展

`CryptoProvider` 提供统一的 `decrypt`、`encrypt` 和 `scheme` 契约。骨架包括：

- `EnvelopeCryptoProvider`：SM2 传输每报文新生成的 16 字节会话密钥，SM4 加密业务载荷，无签名。
- `StaticSm4EcbCryptoProvider`：使用 `RegionProfile` 注入的静态 key 执行 SM4-ECB。
- `CryptoPrimitives`：隔离具体国密库。目标中心确认 Hutool/BouncyCastle 等批准库及兼容版本后实现。

## 新增一笔交易

1. 在 `service-api/in` 和 `service-api/out` 增加请求、响应 DTO，文档字段大小写保持不变。
2. 在相应 API 接口增加一个强类型方法。
3. 在 `constent/Const` 增加中性交易常量和配置键，不写地区码值。
4. 新增交易 Context 和 Manager，继承 `AbstractBizManager`。
5. 在 `callDownstream` 和 `assembleResponse` 中组合配置化 Adapter；变化字段和码值写入 `RegionProfile`。
6. `bizProcessor` 只保留人工业务桩，待业务规则确认后由人工填写。
7. 新增 Interact 薄壳，继承 `AbstractInteractTemplate`，manager 委托保持唯一业务调用行。
8. 为 HTTP 增加一交易一端点；需要 Socket 时再注册交易码处理器。
9. 只有确认需要落库时才增加 model、Mapper 和 XML，不提前虚构表或 SQL。
10. 增加对应冒烟用例并执行 Java 8 编译、XML 校验和脱敏审计。

## 技术栈占位

父 POM 说明了待接入的 Dubbo、行内父框架、配置中心、分布式任务、MyBatis、DB2/MySQL、CXF、限流、Redis 和国密库。当前不声明虚构版本，源码只依赖 JDK 8；接入时应使用行内制品库批准的坐标和版本。

JSON/XML Codec、Redis 流水号、CXF 客户端、Socket 网络发送、国密原语和容器启动均为明确的接入占位。`MockBackend` 用于结构验证，不模拟真实下游接口。

## 编译与验证

安装 Maven 后可编译三个模块：

```bash
mvn clean package
```

在没有 Maven 的环境中，可直接验证所有源码的 Java 8 兼容性并运行无 JUnit 冒烟测试：

```bash
BUILD_DIR=/tmp/gjjadapter-skeleton-build
find gjjadapter-service-api/src/main/java \
     gjjadapter-db/src/main/java \
     gjjadapter-service-impl/src/main/java \
     gjjadapter-service-impl/src/test/java \
     -name '*.java' -print0 \
  | xargs -0 javac --release 8 -Xlint:all -d "$BUILD_DIR"
java -cp "$BUILD_DIR" com.example.gjjadapter.SkeletonSmokeTest
```

资源 XML 可使用以下命令检查语法：

```bash
find . -name '*.xml' -print0 | xargs -0 -n1 xmllint --noout
```

逻辑层与物理模块的对应关系见 [LOGICAL_LAYER_MAPPING.md](LOGICAL_LAYER_MAPPING.md)。
