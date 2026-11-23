# 第一阶段：用 Node 构建 React 前端（产物输出到 /monitor/static）
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

# 第二阶段：Python 运行环境，只拿前端的构建产物，不带 Node
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.8.17 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 TZ=Asia/Shanghai

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY monitor ./monitor
COPY --from=web /monitor/static ./monitor/static
COPY config.yaml ./

CMD ["uv", "run", "--no-sync", "python", "-m", "monitor"]
