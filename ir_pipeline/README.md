# 文档到 IR 提取链与决策节点（任务 4、5）

`ir_pipeline` 接通流水线前半段：接口文档经过节点①五个窄 LLM 任务形成前五个 IR
分组，再由节点③按规则生成 `generationDecisions`。本目录不包含人工确认网页、
LangGraph 编排或 Java 模板生成；后半段继续由 `ir_engine` 负责。

普通用户不直接运行本目录的命令行入口。完整操作统一从 `webapp/app.py` 的
“接口智能适配 Agent”页面进入；以下命令仅用于开发调试、故障定位和自动化测试。

需要真实模型时，只在项目根目录 `.env` 中配置一次：

```dotenv
LLM_API_KEY=你的模型服务 API key
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat
LLM_TIMEOUT=120
```

提取器和决策器会通过共享 LLM 客户端自动读取该文件，无需在终端设置环境变量。

## 节点①：窄任务提取

```bash
.venv/bin/python -m ir_pipeline.extractor \
  --document ir/example-interface-document.md \
  --output generated/example-node1-extraction.json \
  --max-attempts 3
```

模型调用被拆为以下独立任务，每个提示词只包含一个输出契约：

1. `transactions`：交易码、名称和入口类型证据。
2. `fieldTables:<transactionCode>`：逐交易请求/响应字段。
3. `codeTables`：码集、维度、码和含义。
4. `cryptography`：方案、算法、编码和配置引用。
5. `communications`：HTTP/socket、格式和字符编码。

每次返回依次经过 JSON 解析、正式 schema 分组校验、文档证据比对和密钥检查。
失败会把校验错误放回下一次提示词，最多重试 `--max-attempts` 次。重试耗时或中断时可
复用同一文档上次已验证成功的任务：

```bash
.venv/bin/python -m ir_pipeline.extractor \
  --document ir/example-interface-document.md \
  --resume generated/example-node1-extraction.json \
  --output generated/example-node1-extraction.json
```

正式 IR schema 不允许 `null`、`UNKNOWN` 或“待人工确认”冒充必填枚举。因此失败内容
不会写入 IR，而是进入产物的 `pendingConfirmations`；此时 `complete=false`，节点③会
拒绝继续。字段 `targetType` 不由模型决定，而是根据 `documentType` 以固定规则归一化；
异构文档中的中文或非标准类型按别名映射，仍无法确定时使用 schema 合法的 `STRING`
作为保守兜底，原始类型文本继续保存在 `documentType` 中。

### 协议一致性旁路核查

节点①产物顶层的 `consistencyFindings` 不属于正式 IR Schema，不改变
`complete` 或 `pendingConfirmations`。`validate_protocol_evidence(...)` 使用确定性规则
比对字段声明与文档样例，检查长度超限、非法码值、请求/响应字段方向和
重复声明冲突。`value`、`参数值`等占位样例记为
`SAMPLE_PLACEHOLDER_UNVERIFIABLE`，只表示“无法验证”。

自然语言矛盾窄任务默认关闭，以免上传阶段增加一次模型请求和等待时间；确定性
协议证据核查仍始终执行。需要启用时，工作流通过 `WorkflowServices` 显式设置
`scan_semantic_consistency=True`，或开发命令行显式加 `--scan-semantic-consistency`。
启用后模型必须返回两个不同证据块中的逐字引文，引文位置由本地程序核验和计算；
有效结果只标记为“候选冲突”，模型失败会写入 `semanticConsistencyAudit`，不阻断后续流程。

## 密钥防护

文档证据发送给模型前会脱敏：PEM 块、访问令牌、长十六进制/Base64，以及
`密钥值/privateKey/keyValue` 等带标签的值均替换为 `[REDACTED_KEY_VALUE]`。模型返回后
再次执行同类扫描，并复用 `ir/validate_ir.py` 的禁止字段检查。产物只保存配置引用、
任务状态和响应摘要，不保存模型原文或文档全文。

## 节点③：规则决策

```bash
.venv/bin/python -m ir_pipeline.decision \
  --input generated/example-node1-extraction.json \
  --output generated/example-complete-ir.json \
  --report generated/example-node3-decision-report.json

.venv/bin/python ir/validate_ir.py generated/example-complete-ir.json
```

节点③本地生成：

- 三模块名和交易 Java 产物名。
- 可由同维度 SOURCE/TARGET 码表按完全相同含义唯一确定的码值 seam。
- `EMPTY_TODO_ONLY` 业务空桩。
- 加密开关、密钥引用、报文格式、字符集、码值映射和下游地址等地区档案元数据。
- `NONE` 持久化计划；前五分组没有表结构时不推测实体、表或 SQL。

`choose_from_enum(...)` 是节点③唯一允许使用 LLM 的接口，只接受调用方给定选项中的
一个值；自由文本、额外键和列表外答案会重试，仍失败则返回待人工确认。明确的样例 IR
无需选择题，决策报告中的 `llmChoiceCount` 为 0。

## 样例产物

- `ir/example-interface-document.md`：不含真实标识的接口说明。
- `generated/example-node1-extraction.json`：真实 API 窄任务提取与续跑审计结果。
- `generated/example-complete-ir.json`：节点③补全后的完整 IR。
- `generated/example-node3-decision-report.json`：规则决策数量和校验结果。

## 测试

```bash
.venv/bin/python -m unittest -v tests.test_ir_pipeline
```

测试使用 mock LLM，不访问网络，覆盖 schema 成功路径、提示词隔离、证据绑定、重试上限、
断点续跑、密钥输入/输出防护、待确认阻断、有限选择以及完整 IR 校验。
