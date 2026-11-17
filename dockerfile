# ============================================================
# agentbridge 多阶段构建 — 小体积 Docker 镜像
#
# 体积策略：
#   - 剔除 Gradio UI（matplotlib/numpy/pandas/pillow 等 ~500MB 大包不再安装）
#   - 使用 python:3.13-slim-bookworm（Debian，lxml/pydantic-core 有预编译 wheel）
#   - 多阶段构建：builder 装依赖 → runtime 仅复制 venv + 应用源码
#   - .dockerignore 排除 .venv、tests、GjjAdapter、node_modules、git 等
#
# 已知限制：
#   - 容器内未安装 LibreOffice，无法将 .doc 文件转换为 .docx
#     （api.py 会返回明确错误提示），用户需预先另存为 .docx 再上传。
#     如需支持可自行在 Stage 2 加：
#       RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-core \
#           && rm -rf /var/lib/apt/lists/*  # 约 +300MB
#
# 前端在镜像内构建（Node stage），无需本地预构建 frontend/dist/
# 构建：
#   docker build -t agentbridge .
# 运行：
#   docker run --rm -p 8000:8000 -v ./generated:/app/generated agentbridge
# ============================================================

# ------------------------------------------------------------
# Stage 1: 装依赖
# ------------------------------------------------------------
FROM python:3.13-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 先只复制依赖清单 —— 让 Docker 利用缓存层，依赖不变时跳过安装
COPY requirements-docker.txt ./

# 创建独立 venv 并安装所有依赖
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements-docker.txt

# ------------------------------------------------------------
# Stage 2: 构建前端（Node 只在此阶段，不进运行时镜像）
# 产物 dist 由下面的 runtime stage 拷走，本地无需预构建
# ------------------------------------------------------------
FROM node:22-bookworm-slim AS frontend

WORKDIR /app/frontend

# 先只复制依赖清单 —— 源码变更时可复用 npm ci 的缓存层
COPY frontend/package.json frontend/package-lock.json ./

# 国内网络加速，无法访问 npmmirror 时可去掉 --registry 参数
RUN npm ci --registry=https://registry.npmmirror.com --no-audit --no-fund

# 复制前端源码（.dockerignore 已排除 node_modules 与 dist）
COPY frontend/ ./

RUN npm run build

# ------------------------------------------------------------
# Stage 3: 提供 JDK 8（depends jar 是 class major 52 即 Java 8 编译的）
# Debian bookworm 仓库已移除 openjdk-8，用 Adoptium Temurin 官方镜像
# 作为中间 stage 拷贝 JDK 目录过来，避免自己管理版本号和下载地址
# ------------------------------------------------------------
FROM eclipse-temurin:8-jdk-jammy AS jdk

# ------------------------------------------------------------
# Stage 4: 运行时镜像
# ------------------------------------------------------------
FROM python:3.13-slim-bookworm AS runtime

ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PORT=8000 \
    LOG_DIR=/app/generated/logs

WORKDIR /app

# 从 builder 整体复制 venv（含 pip 包、Python stdlib 扩展）
COPY --from=builder /opt/venv /opt/venv

# 从 JDK stage 复制 JDK 8 目录（约 110MB，比 apt-get openjdk-17 还瘦）
COPY --from=jdk /opt/java/openjdk /usr/lib/jvm/java-8-openjdk-amd64

ENV JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64 \
    PATH=/usr/lib/jvm/java-8-openjdk-amd64/bin:$PATH

RUN java -version && javac -version

# 复制应用源码（.dockerignore 已排除 .venv、tests、GjjAdapter、node_modules 等）
COPY core/           ./core/
COPY ir/             ./ir/
COPY ir_agent/       ./ir_agent/
COPY ir_engine/      ./ir_engine/
COPY ir_pipeline/    ./ir_pipeline/
COPY project_distiller/ ./project_distiller/
COPY webapp/         ./webapp/

# 前端构建产物（来自 Stage 2 的 Node 构建）
COPY --from=frontend /app/frontend/dist ./frontend/dist/

# 品牌静态资源
COPY assets/         ./assets/

# 运行时可写目录（上传 / 任务产物）
RUN mkdir -p /app/generated \
    && groupadd --system appuser \
    && useradd  --system --gid appuser --home-dir /app --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# 覆盖 api.py 里硬编码的 host=127.0.0.1，容器内需绑定 0.0.0.0
CMD ["uvicorn", "webapp.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
