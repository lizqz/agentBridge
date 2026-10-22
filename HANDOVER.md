# AgentBridge 项目交接文档

> 核对日期：2026-08-19；当前分支：`frontend_react`。本文以当前代码和任务一、任务二的实际排查结果为准。

## 1. 项目概述

AgentBridge 是一个把接口规范转换为中间表示（IR），经人工确认后生成或扩展 Java 接口适配工程并执行结构化验证的单页工具。
当前可完成受支持文档的提取、引导确认、规则决策、默认三模块骨架生成、已有 HTTP Java 工程副本扩展、项目骨架蒸馏和结果下载。
当前不能替代真实业务开发与联调：通用 DOCX 识别尚有格式依赖，真实加解密、业务逻辑、数据库持久层及已有工程 Socket 扩展尚未实现。

## 2. 目录结构说明

### 2.1 根目录文件夹

| 目录 | 用途 |
| --- | --- |
| `.git/` | Git 元数据和版本历史，不属于应用运行内容。 |
| `.pytest_cache/` | Pytest 本地缓存，可由测试重新生成。 |
| `.ruff_cache/` | Ruff 静态检查缓存，可重新生成。 |
| `.venv/` | 本地 Python 虚拟环境，可根据 `requirements.txt` 重建。 |
| `GjjAdapter/` | Java 适配工程参考材料和测试夹具，包含蒸馏、扩展所用骨架及 ZIP，不是 Python/React 主程序。 |
| `assets/` | Logo、字体等网页品牌资源，由 FastAPI 挂载到 `/brand-assets`。 |
| `core/` | 共享底层能力，包括配置、模型客户端、DOCX 表格解析、旧码值映射、DTO/枚举生成和加解密占位接口。 |
| `experiments/` | 长沙文档泛化、加密语义等受控评估脚本与夹具，不进入生产主链。 |
| `frontend/` | 当前生产 React 19、TypeScript、Vite 单页前端，包含源码、Vitest 测试和 `dist/` 构建产物。 |
| `generated/` | 运行上传、工作流产物、蒸馏运行、内容缓存、SQLite、演示及实验快照的混合区，详见下文。 |
| `gongjijin-agent-blueprint/` | 脱敏的五节点、蒸馏、安全设计和契约参考知识包；当前运行时不会自动加载。 |
| `ir/` | IR 数据契约层：Schema、示例和跨分组安全校验；定义“数据应该长什么样”。 |
| `ir_agent/` | LangGraph 编排层：串联节点①至⑤，管理人工暂停、恢复和有限重试。 |
| `ir_engine/` | 确定性生成与验证层：由完整 IR 生成或扩展 Java 工程，并做编译和结构检查。 |
| `ir_pipeline/` | 文档到 IR 的前半段：证据读取、节点①提取、节点②确认辅助和节点③规则决策。 |
| `project_distiller/` | Java ZIP 骨架蒸馏核心：安全解压、Depends 分析、规则/AI 七层分类、报告和骨架契约。 |
| `tests/` | Python 回归与集成测试，覆盖 core、IR、工作流、Web API、认证、蒸馏、扩展和持久化。 |
| `webapp/` | 服务端接入层：FastAPI 主后端、保留的 Gradio 调试入口、认证、确认、缓存和 SQLite 任务存储。 |
| `初始码值转换验证/` | 早期 OCR 得到的 Java 常量研究材料，仅用于追溯，不进入当前主链。 |
| `接口文档/` | 义乌、温州、天津、直连、结算等真实 DOCX 样本；当前不能认为这些样本均可正确识别。 |

四个 IR 目录的边界是：`ir/` 定义契约，`ir_pipeline/` 把文档变成待确认或完整 IR，`ir_engine/` 把完整 IR 确定性变成 Java 并验证，`ir_agent/` 负责按五节点编排前三者。

### 2.2 `frontend/` 与 `webapp/`

两者不是两套并列的生产前端。`frontend/` 是用户使用的 React 界面；`webapp/api.py` 是生产 FastAPI 后端，同时在构建后把 `frontend/dist` 托管到根路径。`webapp/app.py` 是保留的 Gradio 兼容和内部调试界面，不是当前主入口。

### 2.3 `generated/` 内容

| 路径 | 内容与生命周期 |
| --- | --- |
| `react-uploads/<uuid>/` | 上传的接口文档和 Java ZIP 副本；目前没有自动清理。 |
| `web-runs/<session>/` | 节点①至⑤阶段 JSON、生成工程和验证报告。 |
| `project-distiller-runs/<uuid>/{source,depends-output,report}/` | 一次真实 Java 项目蒸馏的解压源码、Depends 输出和报告。 |
| `project-distiller-cache/<sha256>/` | 以 ZIP 内容摘要为键的蒸馏结果缓存。 |
| `integrated-runs/<uuid>/` | 旧 Gradio 整合流程产生的历史运行。 |
| `agentbridge.sqlite3` | 已完成任务、工程 ZIP 和报告的持久化数据库；属于需要备份和保护的业务数据。 |
| `contract-preview/` | 契约/报告预览快照；当前后端仍将其中固定摘要作为演示回退，不能直接当普通缓存删除。 |
| 其他目录和根部 JSON | 演示、验收快照、受控实验或节点阶段示例，不代表全部真实文档已通过验证。 |

`generated/` 已被 Git 忽略，但仓库中仍可能存在此前已跟踪的历史快照；它不是可以整体清空的纯临时目录。部署时应对上传、运行、缓存和 SQLite 分别制定保留、备份、配额与清理策略。

## 3. 环境配置和启动方式

### 3.1 版本与依赖

- Python 3.9 或更高版本；当前 `.venv` 为 Python 3.9.6。仓库没有 `python_requires` 等机器约束。
- Node.js 20.19+ 或 22.12+；锁定的 Vite 7.3.6 要求 `^20.19.0 || >=22.12.0`。当前环境为 Node 22.15.0、npm 10.9.2。
- JDK 8 或更高版本，建议使用 JDK 8、11 或 17。当前校验器面向 Java 8 并开启 `-Werror`，JDK 21 可能因“Java 8 目标过旧”警告导致校验失败。
- 至少预留 4 GB 内存；单次 Depends 分析会启动 `-Xmx2g` JVM。
- 如需上传旧版 `.doc` 接口文档，需安装 LibreOffice（`libreoffice` 或 `soffice` 在 PATH 上），后端用其 headless 模式转成 `.docx` 后再解析；本机当前未安装，上传 `.doc` 会收到明确的转换失败提示。

在项目根目录安装 Python 依赖并构建前端：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cd frontend
npm ci
npm run build
cd ..
```

### 3.2 环境变量

项目根目录使用已被 Git 忽略的 `.env`，仓库提供 `.env.example` 作为无敏感值的配置模板。

| 变量 | 是否必需 | 含义 |
| --- | --- | --- |
| `LLM_API_KEY` | 必填 | LLM 服务 API Key。向后兼容：未设置时会尝试读取 `DEEPSEEK_API_KEY`。 |
| `LLM_BASE_URL` | 可选 | LLM 服务 Base URL，默认 `https://api.deepseek.com`；替换为行内模型地址即可切换模型服务。 |
| `LLM_MODEL` | 可选 | 模型名，默认 `deepseek-chat`；行内模型按实际模型名填写。 |
| `LLM_TIMEOUT` | 可选 | 请求超时秒数，默认 `120`。 |
| `AGENTBRIDGE_PASSWORD_HASH` | 可选，但必须与 session secret 成对配置 | 网页共享访问密码的 PBKDF2-SHA256 哈希。 |
| `AGENTBRIDGE_SESSION_SECRET` | 可选，但必须与 password hash 成对配置 | 登录 Cookie 签名密钥，至少 32 个字符。 |
| `AGENTBRIDGE_COOKIE_SECURE` | 按部署方式配置 | 本地 HTTP 设为 `false`；HTTPS 反向代理后设为 `true`。 |
| `DEPENDS_JAR_PATH` | 可选 | 覆盖 Depends JAR 路径；不设置时使用内置 v0.9.7 JAR。 |

`LLM_API_KEY` 和兼容变量 `DEEPSEEK_API_KEY` 均未设置时，服务会在启动阶段给出配置错误。只配置认证变量中的一项也会导致启动失败；两项都不配置时认证关闭。不要把真实密钥写入源码、日志、生成 IR 或交接文档。

### 3.3 生产启动

先完成 React 构建，再在项目根目录启动一个 worker：

```bash
.venv/bin/python -m uvicorn webapp.api:app \
  --host 127.0.0.1 \
  --port 8000 \
  --workers 1
```

访问 `http://127.0.0.1:8000`，并检查：

```text
http://127.0.0.1:8000/api/health
http://127.0.0.1:8000/api/tasks
http://127.0.0.1:8000/
```

必须暂时保持单 worker：活动 LangGraph 会话、蒸馏 job、锁和部分上下文仍在进程内存中。完成任务已写入 SQLite，未完成任务会在进程重启后丢失。

### 3.4 开发启动

分别启动后端和 Vite：

```bash
# 终端一，项目根目录
.venv/bin/python webapp/api.py

# 终端二
cd frontend
npm run dev
```

访问 `http://127.0.0.1:5173`；Vite 会把 `/api` 和 `/brand-assets` 代理到 `127.0.0.1:8000`。

## 4. 核心流程说明

权威编排位于 `ir_agent/workflow.py:105-270`，流程为“提取 -> 人工确认 -> 规则决策 -> 工程生成 -> 自动验证”。节点⑤失败只返回节点④，默认最多生成三次；不会重新提取或确认。

| 节点 | 主要代码 | 输入 | 输出 |
| --- | --- | --- | --- |
| ① 文档提取 | `ir_pipeline/document.py`、`ir_pipeline/extractor.py`，由 `ir_agent/workflow.py:111-129` 调用 | DOCX/Markdown/TXT、IR Schema、模型调用器和最多重试次数 | `node1-extraction.json`，含 `partialIr`、`pendingConfirmations`、一致性发现、语义审计和任务轨迹 |
| ② 人工确认 | `ir_agent/workflow.py:131-154`、`ir_pipeline/confirmation.py`、`webapp/api.py` 的确认接口 | 节点①产物、用户逐项选择与显式确认 | 经前五组校验的 `confirmed-ir.json`；未消除可操作待确认项时拒绝继续 |
| ③ 规则决策 | `ir_pipeline/decision.py:385-458` | 已确认的前五组 IR | `complete-ir.json` 和 `node3-decision-report.json`，补齐模块/产物命名、适配点、业务空桩、地区项和持久化决策 |
| ④ 工程生成 | `ir_engine/generator.py:727-759`；已有工程模式另用 `webapp/integration_mode.py` 和 `ir_engine/blueprint_extension.py` | 完整 IR；扩展模式还输入原 Java ZIP 副本、骨架模板和已确认蓝图 | 默认生成父工程及 api/db/impl 三模块、`generation-manifest.json`；扩展模式只修改解压副本，不写原 ZIP |
| ⑤ 自动验证 | `ir_engine/validator.py:973-1003` | 完整 IR、生成工程、Schema | `validation-report-attempt-N.json` 和最终 `validation-report.json`，覆盖 Java 编译、业务空桩、密钥字面量和 IR 落地完整性 |

节点③当前完全是确定性规则，`node3-decision-report.json` 中 `llmChoiceCount=0`。节点⑤验证的是编译与结构约束，不等同于真实下游连通、业务正确性或真实加解密联调。节点⑤回退到节点④时没有把失败内容转化为新的生成参数，确定性生成缺陷通常会原样重试。

## 5. 已知问题和限制

### 5.1 接口文档异构格式识别已部分修复

**当前状态：已部分修复，仍不能视为完全支持所有 DOCX 版式。**

原根因不是文件名或前端上传限制，而是解析器把省直样本的精确表头、`ZJSZ` 交易码、`4.x/5.x` 章节和固定方向词写成了通用规则；同时，任意字段表命中后会全局进入 `structured_mode`，使未识别的交易或分组失去模型回退。

本轮已完成：

- 字段表改为表头别名和布局评分，支持“字段名/参数名/节点属性”等变体、类型/必填别名、第一或第二行表头及合并表头。
- 交易码支持 `ZJSZ001`、`HTB108`、`GHJK0001` 等字母数字组合及强上下文中的 4-8 位纯数字编码，并避免将日期、长度、返回码和正文交叉引用误识别为交易。
- 章节和请求/响应方向改为根据标题样式、编号和关键词判断，不再只依赖 `4.x/5.x` 或少数固定词。
- `structured_mode` 已拆成交易和分组级判定；某笔交易缺失字段表时只回退该交易，码表、加解密和通讯也各自判断。
- DOCX 证据保留段落/表格原始块顺序，模型回退改为按交易或主题切片，不再把整份文档作为单笔交易输入。

修复后的实文档回归结果：

| 文档 | 字段表 | 交易 | 结论 |
| --- | ---: | ---: | --- |
| 义乌快贷银行接入 | 1 | 1 | 已从原先的全部未识别提升到可识别 `custinfoUcc` 及其混合方向字段表。 |
| 公积金中心和银行直连接口 | 27 | 15 | 已识别 `HTB108` 等非 `ZJSZ` 交易及对应字段表。 |
| 省直公积金原样本 | 8 | 4 | 原有识别结果没有退化，仍可识别 4 个码表和 13 个样例。 |

义乌和银行直联文档已固定到 `tests/fixtures/docparse/` 并加入“字段表数量大于 0、交易数量大于 0”的基础回归。

剩余限制：天津、温州及 `接口文档/` 中其他版式尚未按同一口径完成交易、字段、码表、样例和证据定位的全面验证；键值表、纵向表和更复杂的非标准章节仍可能需要新规则。因此当前结论是“已部分修复”，后续仍需持续扩展异构文档回归集，不能宣称已完全修复。

### 5.2 ZIP 上传后的“一分钟锁定”和并发

**排查结论：一分钟不是后端任务锁，而是缓存命中后的固定 60 秒演示回放；前端在当前页面禁用了上传控件，但后端仍接受其他上传。**

具体证据和实测：

- `webapp/api.py:110` 定义 `DEFAULT_DEMO_REPLAY_SECONDS = 60.0`；缓存结果已在 job 中，但 `_replay_payload`（`webapp/api.py:2008` 起）在 60 秒结束前不返回 `result`。
- `frontend/src/App.tsx:2582-2616` 仅根据 `busy` 禁用当前页面的 ZIP 选择和开始分析按钮；它不是后端锁。新标签页、刷新后或直接调用 API 仍可再次上传。
- 后端每次上传都会创建新 job ID；未命中缓存时，`webapp/api.py:2313-2344` 为每个任务启动新的 daemon thread。
- 不同 SHA 的 ZIP 使用 UUID 上传/运行目录并行处理，正常情况下不会互相覆盖；相同 SHA 通过进程内摘要锁串行分析，后到任务会复用缓存。
- 在隔离的 `127.0.0.1:8765` 实测两个不同 ZIP 相隔 13.9 ms 提交：两次均返回 HTTP 202，前一任务未被中断，两者约 60.19 秒后均完成，摘要与各自输入一致，后端日志无报错。

当前行为在“文件不覆盖、前任务不被中断”这一层面可用，但在资源层面不安全：线程没有全局上限，每个任务可能启动 `-Xmx2g` 的 Depends JVM并并发调用模型；job、锁都只在单进程内，任务状态无持久化和清理机制。排查时 `generated/react-uploads/` 已有 1,417 个目录、约 828 MB，也证明缺少生命周期治理。

修复优先级：缓存命中立即完成；引入有界 worker 队列和全局并发上限；把 job 状态持久化；支持排队位置、取消和失败恢复；相同 SHA 共享同一个 Future；为 job、缓存、上传建立 TTL、磁盘配额与定期清理；补充包含 job ID、SHA、阶段和耗时的结构化日志。

### 5.3 其他限制

- `core/codegen.py` 的真实加解密集成仍固定返回 `pending` 和空代码；当前工程只生成算法/密钥配置引用元数据。
- 业务方法按契约只生成 `TODO(人工业务)`；已有工程扩展还会保留 `TODO(人工适配)`，不能视为业务完成。
- 节点③默认把持久化决策设为 `NONE`，不会猜测或生成表、实体和 SQL。
- 已有工程增量扩展当前只支持 HTTP Controller 入口，Socket 扩展会被拒绝。
- 最终通信 Schema 当前只覆盖 HTTP/SOCKET、JSON/XML、UTF-8/GBK 等窄枚举。
- 上传 `.doc` 依赖 LibreOffice headless 转换；未安装时接口明确报错并提示手动另存为 `.docx`，不会静默失败。
- 活动工作流和蒸馏 job 为进程内状态；服务重启丢失未完成任务，多 worker 不受支持。
- 认证是可选的本地共享密码；未同时配置认证变量时，当前服务可能处于无登录保护状态。
- `_save_upload` 未在应用层限制原始 HTTP 请求体大小，需要由反向代理/网关限制。
- 根 `README.md` 引用了当前不存在的 `统一网页演示操作说明.md`，部分子目录 README 仍把 Gradio 写成普通网页入口，存在文档漂移。

## 6. 迁移到行内环境需要做的事

- [ ] 将 `LLM_BASE_URL` 改为行内模型网关地址，`LLM_MODEL` 改为行内模型名，`LLM_API_KEY` 填入行内凭据；切换模型服务不需要修改代码。
- [ ] 验证行内模型的鉴权头、请求/响应格式、严格 JSON 输出、超时、重试、证书/TLS、审计和中文长文档能力。
- [ ] 通过行内 Secret Manager 或容器 Secret 注入密钥，禁止把 `.env` 或凭据打入镜像、源码和日志。
- [ ] 在离线源镜像并安装 Python 3.9+、Node 20.19+/22.12+、npm 和 JDK 8/11/17 依赖；生产镜像可只保留构建后的 `frontend/dist`。
- [ ] 行内部署时需要安装 LibreOffice（提供 `libreoffice`/`soffice` 命令），否则 `.doc` 接口文档无法自动转换为 `.docx`。
- [ ] 审批或替换内置 Depends v0.9.7，核对许可证、SHA256、JAR 安全扫描结果和 `java` 可执行路径。
- [ ] 外置 SQLite、上传、运行和缓存路径，配置持久卷、文件权限、备份、恢复、留存、脱敏和磁盘告警。
- [ ] 用行内 SSO/IAM、RBAC 和用户审计替换可选的本地共享密码，并在反向代理启用 HTTPS、访问日志和限流。
- [ ] 在活动会话、job、锁和下载上下文迁移到共享持久存储之前，继续保持单 worker、单实例。
- [ ] 引入有界任务队列、全局并发限制、排队提示、取消、TTL、磁盘配额和自动清理。
- [ ] 在网关配置上传大小、文件类型、恶意压缩包防护和长任务超时；当前建议上游读写超时至少 600 秒。
- [ ] 用行内真实 DOCX 模板回归交易、字段、码表、样例和证据定位，不能只使用省直样本验收。
- [ ] 用行内 Java 工程复测 Depends 覆盖、七层分类、JDK 编译、模型输出、生成代码、HTTP/Socket 协议和网络超时。
- [ ] 为真实加解密、下游连接、业务逻辑和数据库落地另设联调与安全验收；节点⑤现有四项检查不能替代这些验收。
- [ ] 建立 SQLite 和生成附件的备份恢复演练、敏感数据分级、操作审计及留存销毁制度。

## 7. 项目当前状态

当前可通过 React 网页完成受支持格式的接口文档提取、人工确认、默认 Java 骨架生成/验证，以及对已有 HTTP Java 工程副本的分析与增量生成；但通用 DOCX 识别、真实加解密/业务/持久层实现、已有工程 Socket 扩展、持久化任务队列与受控并发尚未完成，节点⑤验证也不等同于真实联调验收。
