# LangGraph 接口适配编排（任务 7）

`workflow.py` 把已有能力组合为一张有状态的图，不重写任何提取、
决策、生成或验证逻辑：

```text
START
  -> extract  节点① ir_pipeline.extractor
  -> confirm  节点② LangGraph interrupt + 人工确认页
  -> decide   节点③ ir_pipeline.decision
  -> generate 节点④ ir_engine.generator
  -> validate 节点⑤ ir_engine.validator
       | PASS -> END
       | FAIL -> generate（最多 3 次）
```

## 普通用户入口

先在项目根目录 `.env` 中配置一次密钥：

```dotenv
LLM_API_KEY=你的模型服务 API key
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat
LLM_TIMEOUT=120
```

然后只启动网页：

```bash
.venv/bin/python webapp/app.py
```

打开“接口智能适配 Agent”标签页并上传接口文档。页面会启动本模块的进程内 LangGraph
会话：节点①完成后在同页显示五组 IR 和待确认项；用户点击“确认并继续生成、验证”后，
页面直接恢复同一张图并展示节点③-⑤进度、生成工程文件和验证报告。用户不需要启动第二个
终端，也不需要手工传递 `node1-extraction.json` 或 `confirmed-ir.json`。

## 内部 CLI

命令行入口保留给自动化测试、开发调试或已有人工确认 IR 的集成场景，不作为普通用户入口：

```bash
.venv/bin/python -m ir_agent.workflow \
  --document ir/example-interface-document.md \
  --confirmed-ir generated/confirmed-ir.json \
  --run-dir generated/agent-demo --clean
```

该模式仍会执行节点①并在 LangGraph 内触发节点② `interrupt`，只是由 CLI 自动提交
已确认文件。它同样自动读取项目根 `.env`。

## 产物

| 路径 | 用途 |
| --- | --- |
| `<run-dir>/node1-extraction.json` | 节点①前五组 IR、待确认项和审计记录 |
| `<run-dir>/confirmed-ir.json` | 节点②校验通过的前五组 IR |
| `<run-dir>/complete-ir.json` | 节点③补齐决策后的完整 IR |
| `<run-dir>/node3-decision-report.json` | 节点③规则决策报告 |
| `<run-dir>/java-project/` | 节点④三模块 Java 工程 |
| `<run-dir>/validation-report-attempt-N.json` | 节点⑤每次验证的完整证据 |
| `<run-dir>/validation-report.json` | 最后一次验证报告 |
| `<run-dir>/workflow-report.json` | 整体状态、产物路径、节点事件和失败详情 |

## 重试与状态

- `validationPassed=true` 时进入 `success` 并结束。
- 验证失败且 `generationAttempts < maxGenerationAttempts` 时，只返回
  `generate`，不经过 `extract`、`confirm` 或 `decide`。
- 达到上限时进入 `failure`，终端打印问题码和原因，同时在
  `workflow-report.json.failureDetails` 保留结构化详情。
- 默认重试上限是 3，可用 `--max-generation-attempts` 修改。
- 网页会话使用进程内 `MemorySaver`，因此确认和后续执行期间不要关闭网页服务进程。

## 测试

```bash
.venv/bin/python -m unittest -v \
  tests.test_ir_confirmation tests.test_ir_agent
```

测试使用现有真实 IR 产物和模拟提取器，不调用网络。一条用例覆盖默认交互提示和
同图恢复；一条让节点⑤首次故意失败、第二次通过，确认节点调用次数为
`1/1/2/2`，且失败详情已带回第二次节点④；另一条连续失败 3 次，确认流程有限停止
并暴露失败明细。
