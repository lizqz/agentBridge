# IR 确定性模板引擎与验证器（任务 2、3）

本目录只负责“已确认 IR -> Java 骨架 -> 自动验证”。生成器不导入或调用任何
LLM、HTTP 客户端或网页框架，不负责文档提取、人工确认、LangGraph 编排和网页展示。

## 生成

```bash
.venv/bin/python -m ir_engine.generator \
  --ir ir/example-ir.json \
  --output generated/example-ir-project
```

若要覆盖以前由本工具生成的目录，增加 `--clean`。清理仅允许作用于包含
`.ir-engine-output` 版本标记的目录，避免误删手工工程。

生成结果固定为父工程和三模块：

- `*-service-api`：三类 API 契约、空公共基类、按 `fieldTables` 生成的请求/响应 DTO。
- `*-db`：按 `persistencePlans` 生成的决策占位；不猜测表、字段或 SQL。
- `*-service-impl`：入口、加密、编排、业务、适配、下游、配置七个逻辑包。

DTO 字段、码值枚举、交易产物和适配 seam 只读取 IR。业务桩的方法体固定只有
`TODO(人工业务)`。加解密与地区配置 Java 常量保存规范化的 IR 元数据，其中密钥只会
出现 `referenceName`，不会出现运行时配置值。

`generation-manifest.json` 保存规范 IR 摘要、IR 产物索引及所有生成文件的 SHA-256，
用于检测文件缺失、额外产物和生成后修改。

## 验证

```bash
.venv/bin/python -m ir_engine.validator \
  --ir ir/example-ir.json \
  --project generated/example-ir-project
```

默认报告写到 `generated/example-ir-project/validation-report.json`，也可用
`--report` 指定位置。报告包含四个独立检查及每个问题的 `code`、文件和期望/实际值：

1. `javac --release 8 -encoding UTF-8 -Xlint:all -Werror` 编译检查。
2. 逐个 brace-match `businessStubs` 方法体，只接受一个人工 TODO 注释。
3. 扫描 `src` 下 Java/资源文件中的 PEM、令牌、长十六进制和 Base64 字面量。
4. 直接解析 DTO、码值枚举、交易常量、入口通讯元数据及 IR 元数据常量，并校验清单。文件集比对忽略标准 `target/` 构建输出，但仍拦截额外源码和资源产物。

## 回归测试

```bash
.venv/bin/python -m unittest -v tests.test_ir_engine
```

测试除正向生成外，还会实施五类篡改，证明业务逻辑、疑似密钥、额外 DTO 字段、错误
码值和 Java 编译错误均会被对应门禁拦截。
