# 逻辑分层与三模块映射

## 映射总览

| 逻辑层 | 物理位置 | 主要类型 | 职责边界 |
| --- | --- | --- | --- |
| entry | `service-impl/controller` | `ExampleQueryController` | HTTP 一交易一端点、开关、边界加解密、Codec 调用 |
| entry | `service-impl/socket` | `SocketGatewayServer`、`TransactionCodeRouter` | TCP 帧处理和交易码分发 |
| orchestration | `service-impl/impl` | `AbstractInteractTemplate`、`ExampleQueryInteractImpl` | 六件套薄壳和 manager 唯一委托 |
| business | `service-impl/manager` | `AbstractBizManager`、`BizProcessor`、`ExampleQueryManager` | 四段编排及人工业务黑盒桩 |
| adaptation | `service-impl/utils`、`service-impl/constent` | 字段、码值、格式、Codec Adapter 和 `Const` | 地区差异适配，不承载业务规则 |
| crypto | `service-impl/utils/crypto` | `CryptoProvider`、`CryptoPrimitives`、两种 Provider | 可插拔边界加解密及国密库隔离 |
| downstream | `service-impl/esb`、`service-impl/socket` | `MockBackend`、`EsbClient`、`SocketClient` | 下游协议边界，不写真实地址和内部字段 |
| config | `service-impl/config` | `RegionProfile`、Registry、各 `Construct`、`FilterConfig` | 地区差异收敛和组件装配 |
| DTO | `service-api/in`、`service-api/out` | `BaseRequest`、`BaseResponse`、交易 DTO | 跨模块契约，无实现逻辑 |
| persistence | `db/db2/model`、`db/db2/mapper` | `AdapterRecord`、`AdapterRecordMapper` | 实体和 MyBatis 扩展点 |

## 依赖方向

```text
gjjadapter-service-impl -> gjjadapter-service-api
gjjadapter-service-impl -> gjjadapter-db
gjjadapter-service-api  -> JDK 8
gjjadapter-db           -> JDK 8（外部 MyBatis 坐标待接入）
```

API 模块不能依赖实现模块。DB 模块不承载交易编排。controller 不实现业务规则，Interact 不直接适配下游字段，manager 不处理密文或网络帧。

## ExampleQuery 归属

| 组成 | 文件位置 | 是否含业务逻辑 |
| --- | --- | --- |
| 请求/响应契约 | `service-api` | 否 |
| HTTP 边界 | `service-impl/controller` | 否 |
| 方法级和交易码路由 | `service-impl/controller`、`service-impl/socket` | 否 |
| 六件套薄壳 | `service-impl/impl` | 否 |
| 交易编排 | `service-impl/manager` | 仅留人工桩 |
| 字段/码值/格式适配 | `service-impl/utils` + `RegionProfile` | 否 |
| 下游 | `service-impl/esb/MockBackend` | 否 |
| 持久化 | 当前交易不使用；`service-impl` 不调用 `db` Mapper | 否 |

## 评审检查点

- 地区变化是否全部进入 `RegionProfile`，而不是散落在 controller 或 manager 常量中。
- 密钥是否只从外部配置注入，源码和资源中是否没有密钥值。
- `bizProcessor` 是否仍为唯一人工业务位置，是否避免生成猜测性规则。
- controller 是否保持边界加解密，内部 DTO 是否始终为明文对象。
- Interact 是否保持薄壳，manager 是否负责完整编排。
- 下游未确认时是否继续使用 `MockBackend`，且未虚构地址、接口名、表名和 SQL。
