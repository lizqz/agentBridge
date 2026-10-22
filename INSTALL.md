# AgentBridge 内网部署安装说明

## 前置条件

| 依赖 | 版本要求 | 用途 |
|---|---|---|
| Docker | 20.10+ | 容器运行环境 |
| 行内 LLM 服务 | 兼容 OpenAI Chat Completions 接口 | 文档语义理解与骨架蒸馏 |

> 如果不使用 Docker，也可以直接在服务器上部署，见“方式二：直接部署”。

镜像为 `linux/amd64` 架构，服务器需为 x86_64 环境。Docker 镜像体积约 2.74GB，压缩传输包约 986MB。

---

## 方式一：Docker 部署（推荐）

### 步骤 1：传输镜像文件

将 `agentbridge-image.tar.gz` 和 `.env.example` 传入内网服务器。

### 步骤 2：加载镜像

```bash
docker load < agentbridge-image.tar.gz
docker images agentbridge
```

加载后应看到 `agentbridge:latest`，大小约 2.74GB。

### 步骤 3：配置环境变量

复制 `.env.example` 为 `.env`，填入实际值：

```bash
cp .env.example .env
```

编辑 `.env`：

```
# 行内 LLM 服务地址（必填）
LLM_API_KEY=<行内模型凭据>
LLM_BASE_URL=<行内模型网关地址，如 http://内网地址/v1>
LLM_MODEL=<模型名称，如 deepseek-chat 或行内模型名>
LLM_TIMEOUT=120

# 网页访问密码（可选，不配置则无密码保护）
AGENTBRIDGE_PASSWORD_HASH=
AGENTBRIDGE_SESSION_SECRET=<随机字符串，建议 32 位以上>
AGENTBRIDGE_COOKIE_SECURE=false
```

### 步骤 4：启动服务

```bash
docker run -d \
  --name agentbridge \
  --restart unless-stopped \
  -p 8000:8000 \
  --env-file .env \
  -v $(pwd)/generated:/app/generated \
  agentbridge:latest
```

> `-v $(pwd)/generated:/app/generated` 把运行产物挂载到宿主机，容器重启后不丢失。

### 步骤 5：验证

```bash
curl http://localhost:8000/api/health
# 返回 {"status":"ok", ...} 表示服务正常
```

浏览器打开 `http://<服务器IP>:8000` 即可使用。

### 停止 / 重启

```bash
docker stop agentbridge
docker start agentbridge
docker restart agentbridge
```

### 查看日志

```bash
docker logs -f agentbridge
```

---

## 方式二：直接部署（不使用 Docker）

### 前置条件

| 依赖 | 版本 | 安装方式 |
|---|---|---|
| Python | 3.9+ | 系统包或 pyenv |
| Node.js | 20.x | nvm 或系统包 |
| JDK | 11+ | `apt install default-jdk-headless` 或 yum |
| LibreOffice | 任意 | `apt install libreoffice-writer`（可选，用于 .doc 转换） |

### 步骤 1：解压源码

```bash
unzip agentbridge-source.zip -d agentbridge
cd agentbridge
```

### 步骤 2：安装 Python 依赖

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 步骤 3：构建前端

```bash
cd frontend
npm ci
npm run build
cd ..
```

### 步骤 4：配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填入行内 LLM 服务地址和凭据（参考方式一步骤 3）
```

### 步骤 5：启动服务

```bash
source .venv/bin/activate
uvicorn webapp.api:app --host 0.0.0.0 --port 8000 --workers 1
```

建议用 `screen` 或 `systemd` 保持后台运行：

```bash
screen -S agentbridge
uvicorn webapp.api:app --host 0.0.0.0 --port 8000 --workers 1
# Ctrl+A D 退出 screen，服务继续运行
```

---

## 切换行内 LLM 模型

只需修改 `.env` 里的三个变量，重启服务即可，不需要改代码：

```
LLM_BASE_URL=http://<行内模型网关>/v1
LLM_MODEL=<行内模型名>
LLM_API_KEY=<行内凭据>
```

---

## 镜像内已打包的依赖版本

| 组件 | 版本 |
|---|---|
| 基础镜像 | `python:3.9-slim`（Debian 13 trixie） |
| JDK | OpenJDK 21 headless（`default-jdk-headless`） |
| Node.js | 20.20.2（NodeSource node_20.x） |
| LibreOffice | 25.2（`libreoffice-writer`，用于 .doc 转换） |
| Python 依赖 | 以项目根目录 `requirements.txt` 为准 |

镜像构建已内置国内网络加速：apt 使用清华镜像、pip 使用清华 PyPI、npm 使用 npmmirror，避免内网环境拉不到 Debian/PyPI/npm 官方源。

---

## 已知限制

- **`.doc` 格式**：需要安装 LibreOffice 才能自动转换；未安装时系统会提示“请将文档另存为 .docx 格式”
- **真实密钥体系**：当前版本生成的是密钥配置占位符，不对接行内持牌密码模块，需后续对接
- **并发任务**：当前单 worker 不支持多任务并发，大型文档分析时建议等待前一个任务完成
- **数据持久化**：Docker 部署时务必挂载 `generated/` 目录，否则容器重启后运行记录丢失

---

## 问题排查

**服务启动失败，提示 LLM 配置错误**
→ 检查 `.env` 里 `LLM_API_KEY` 是否填写，`LLM_BASE_URL` 格式是否正确（需包含 `/v1`）

**上传文档后提示“请将文档另存为 .docx”**
→ 安装 LibreOffice：`apt install libreoffice-writer`，重启服务

**骨架蒸馏一直卡在分析中**
→ 查看服务日志，确认 Depends JAR 能正常运行：`java -version`

**生成的字段 targetType 大量为空**
→ 最新版本已在 `ir_pipeline/extractor.py` 中修复类型映射与兜底推断；如仍出现，请确认部署的是最新源码。
