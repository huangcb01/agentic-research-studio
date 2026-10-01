# 个人 Agentic 知识库 —— 后端镜像（仅基础依赖；本地模型栈按需另装）
FROM python:3.12-slim

WORKDIR /srv/akb
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH="/srv/akb/.venv/bin:$PATH"

# git：notes/ 同步层的 auto-commit / pull / rebase 依赖它
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "uv"

# 依赖层缓存：先拷清单装依赖
COPY pyproject.toml uv.lock README.md ./
RUN uv venv /srv/akb/.venv \
    && uv sync --frozen --no-install-project --extra dev

# 再拷源码并安装本项目（editable 不需要，uv 会构建安装 app 包）
COPY . .
RUN uv sync --frozen

# 数据目录：由 compose 挂载卷到 /srv/akb/data
# 同步边界：data/raw data/notes data/state 需同步；data/cache 忽略
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]