# 接口适配 IR 任务 1 说明

本目录只实现设计说明书“任务 1：定义 IR schema 与样例”，不包含模板引擎、代码生成、LangGraph 编排或网页改造。

## 产物

| 文件 | 用途 |
| --- | --- |
| `interface-adapter-ir.schema.json` | Draft 2020-12 JSON Schema，定义完整 IR 契约 |
| `example-ir.json` | 使用 `TX_A` / `ExampleQuery` 的中性完整样例 |
| `validate_ir.py` | schema 校验、跨分组引用校验和密钥明文防护检查 |
| `README.md` | 六分组字段与节点①②③的责任说明 |

IR 顶层严格包含版本号和六个业务分组：`transactions`、`fieldTables`、`codeTables`、`cryptography`、`communications`、`generationDecisions`。IR 保存结构化事实和确定后的决策，不保存任何 Java/Python 代码。

## 节点责任

节点②不负责推导新规则，只核对并修正文档事实。节点③只在固定枚举和规则内作决策，不生成代码。

| IR 分组 | 字段 | 首次填写 | 后续处理 |
| --- | --- | --- | --- |
| 交易清单 | `transactionCode`、`transactionName`、入口类型线索 | 节点① AI 提取 | 节点②逐项确认；最终入口需与节点③的通讯决策一致 |
| 字段表 | 字段原名、描述、`documentType`、必填、备注、码值维度、格式线索 | 节点① AI 提取 | 节点②确认并保持原始大小写 |
| 字段表 | `targetType` 及可确定的长度、精度、scale | 节点③固定规则归一化 | 不允许模板再猜测文档类型 |
| 码值表 | 维度、码集、码、含义、适用交易 | 节点① AI 提取 | 节点②确认；源码/目标码关系由节点③写入码值 seam |
| 加解密 | 文档中的算法、编码、密钥配置项线索 | 节点① AI 提取 | 节点③从 `NONE`、`ENVELOPE_SM2_SM4`、`STATIC_SM4_ECB` 中选择方案并归一化参数 |
| 通讯/入口 | HTTP/socket、JSON/XML、UTF-8/GBK 等文档事实 | 节点① AI 提取 | 节点③确定方法级、交易码或 manager 旁路，并补齐对应 HTTP/Socket 结构 |
| 生成决策 | 三模块命名、交易产物命名 | 节点③规则决策 | 模板只读取，不再解释名称 |
| 生成决策 | 字段、码值、格式 `adaptationSeams` | 节点③规则决策 | 明确哪些适配代码需要生成及映射关系 |
| 生成决策 | `businessStubs` | 节点③规则决策 | 每笔交易必须有业务桩，策略固定为 `EMPTY_TODO_ONLY` |
| 生成决策 | `regionProfileItems` | 节点③规则决策 | 只定义每地区配置项的元数据和外部引用，不存配置值 |
| 生成决策 | `persistencePlans` | 节点③规则决策 | 明确不落库或只生成持久层占位，禁止猜测表和 SQL |

推荐的状态流转如下：

1. 节点①只填可从文档找到证据的字段，无法确定时不得编造。
2. 节点②展示交易、字段和码值等文档事实，人工确认或修正。
3. 节点③基于确认结果填充枚举化决策，产出符合本 schema 的最终 IR。
4. 后续节点④只能读取最终 IR 套模板，不允许重新理解接口文档。

## 安全约束

加解密对象只接受以下引用结构：

```json
{
  "referenceType": "CONFIG_ITEM",
  "referenceName": "adapter.region.crypto.peer-public-key"
}
```

`referenceName` 只能是配置项名、环境变量名或密钥别名。schema 中没有 `keyValue`、`privateKey`、`secretValue` 等明文字段，所有对象均使用 `additionalProperties: false` 拒绝额外属性。校验脚本还会检查常见私钥块、访问令牌、长十六进制和 Base64 密钥形态。

`regionProfileItems` 同样只保存配置项元数据与引用。密钥引用对应的档案项必须标记 `sensitive: true`；实际密钥、公私钥、静态 key 和真实下游地址不属于 IR 数据。

## 校验

安装项目依赖后，在项目根目录运行：

```bash
python -m pip install -r requirements.txt
python ir/validate_ir.py
```

校验其他 IR：

```bash
python ir/validate_ir.py path/to/instance.json
python ir/validate_ir.py path/to/instance.json --schema path/to/schema.json
```

脚本先检查 schema 自身是否合法，再做实例结构校验。结构通过后继续检查 JSON Schema 无法表达的跨分组约束：

- 交易码、码集 ID、seam ID 和配置引用唯一。
- 每笔交易都有且只有一份字段表、通讯绑定、加解密策略、产物命名、业务桩和持久化决策。
- 交易清单和通讯入口类型一致。
- 字段引用、码表维度、源/目标码映射真实存在于 IR。
- 加解密引用均声明为地区档案项，密钥引用项标记为敏感。
- 三模块名称与 `modulePrefix` 一致。
- 加解密分组中不出现疑似密钥或令牌明文。

样例预期输出：

```text
IR 校验通过: example-ir.json 符合 Draft 2020-12 schema 和跨分组约束
```
