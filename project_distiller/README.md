# 项目骨架蒸馏

该模块独立接收 Java 源码 ZIP，调用 Depends CLI 生成 `file` 与
`structure` 两种依赖图，再按以下固定优先级分类生产类：

```text
显式注解 > 精确包名 > 类名后缀 > 依赖方向
```

同一优先级命中多个层，或依赖方向不能唯一区分时，规则结果仍如实为
“无法判断”。规则分类器不做加权打分。

在规则分类之后，AI 会独立阅读每个类的完整源码、注解和 Depends 双向依赖证据，
给出七层之一的初步判断与具体理由。两者一致标记“高置信度”；层级不一致或
规则无法判断时，标记“存在分歧，建议人工复核”。程序不会隐藏分歧，也不会让
任何一方静默覆盖另一方。

## 网页入口

从项目根目录启动现有 Gradio 应用：

```bash
.venv/bin/python webapp/app.py
```

打开“项目骨架蒸馏”标签页，上传 `.zip` 后点击“开始分析”。最上方优先展示面向
面向项目干系人和工程团队的专业“AI 骨架解读报告”；汇总行展示 AI 各层数量、高置信度数、需复核数和
规则无法判断占比。下方表格逐类并列展示 AI 初判与理由、规则核验与依据、
交叉状态和人工标注对照，并提供 `skeleton-template.v1.json`
骨架模板下载。Markdown 解读报告仍保留在本次运行目录中，作为人类可读的
审计辅助，不再作为后续生成环节的输入。
人工对照只读取压缩包内现有的 `LOGICAL_LAYER_MAPPING.md`；文档未覆盖或
同时命中多个人工层级时，该列会如实显示“人工表未标注”或“人工表存在冲突”。

AI 分析与项目其他能力共用根目录 `.env` 中的 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` 和 `LLM_TIMEOUT`。未设置 `LLM_API_KEY` 时兼容读取 `DEEPSEEK_API_KEY`。密钥未配置、AI 返回
不完整或调用失败时，本次分析会在页面明确报错并清空旧结果，不会把空的 AI
结果伪装成成功。

## Depends 运行时

默认使用 `vendor/depends/depends-0.9.7.jar`。它来自 Depends 官方 v0.9.7 Release，
启动分析前会校验固定 SHA-256。来源、校验值和上游许可见 `vendor/depends/ORIGIN.md`、
`vendor/depends/SHA256SUMS`、`vendor/depends/LICENSE` 和 `vendor/depends/licenses/`。

运行需要 Java 8 或更高版本。若 Java、JAR、输出图或源码覆盖率不满足要求，分析会失败并
在网页明确显示原因，不会用空图生成正常外观的结果。需要测试其他 Depends 构建时，可通过
`DEPENDS_JAR_PATH` 指定 JAR；自定义 JAR 不使用内置版本的固定哈希。

## 输出与隔离

每次网页运行写入 `generated/project-distiller-runs/<run-id>/`，其中包括 Depends 原始图、
`skeleton-template.v1.json`、Markdown 审计报告和旧版诊断 JSON。正式 Schema 位于
`schemas/skeleton-template.v1.schema.json`。`generation-blueprint.v1.json` 只有在同时提供
已确认 IR、已选骨架模板和本次生成位置时才会构造，不会在单独蒸馏时伪造。
上传内容采用有条目数、解压大小和压缩比上限的安全解压流程。

独立“项目骨架蒸馏”标签页仍不共享 Agent 会话。Agent 内另提供显式的“基于已有 Java
工程新增接口”任务模式：用户确认模板和七类生成位置后，程序构造 READY 的
`generation-blueprint.v1.json`，每笔交易包含独立 API 契约、请求/应答 DTO、Controller、
Interact、Manager 和 Context。生成器从原 ZIP 重建 staging 副本，只新增蓝图声明的文件；
任一同名路径、摘要不一致、未确认项或保护策略冲突都会在写入前报错。验证报告同时检查
变更清单、实际 Java 包/类型关系、IR 字段、敏感字面量和 Java 8 全工程编译。
