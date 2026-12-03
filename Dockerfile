FROM node:22-alpine AS frontend

ARG NPM_REGISTRY=https://registry.npmjs.org

WORKDIR /app/frontend
ENV PNPM_HOME=/pnpm
ENV PATH=$PNPM_HOME:$PATH
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
ENV npm_config_update_notifier=false

RUN corepack enable \
    && corepack prepare pnpm@10.15.0 --activate \
    && pnpm config set registry "${NPM_REGISTRY}"

COPY frontend/package.json frontend/pnpm-lock.yaml* ./

RUN pnpm install --frozen-lockfile || pnpm install --no-frozen-lockfile

COPY frontend/ ./
RUN pnpm build

FROM python:3.12-slim-bookworm AS runtime

LABEL org.opencontainers.image.title="BiliDock" \
      org.opencontainers.image.description="Self-hosted Bilibili web client with speech-to-text" \
      org.opencontainers.image.licenses="GPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/firice/bilidock" \
      org.opencontainers.image.documentation="https://github.com/firice/bilidock#readme"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=Asia/Shanghai \
    BILIDOCK_DATA_DIR=/data \
    BILIDOCK_FRONTEND_DIR=/app/frontend/dist \
    HF_HOME=/data/models/hf \
    XDG_CACHE_HOME=/data/cache

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        ffmpeg \
        libgomp1 \
        tini \
        tzdata \
        util-linux \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY --from=frontend /app/frontend/dist ./frontend/dist
COPY docs ./docs
COPY README.md ./README.md

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin bilidock \
    && mkdir -p /data \
    && chown -R bilidock:bilidock /data /app

COPY docker/entrypoint.sh /usr/local/bin/bilidock-entrypoint
RUN chmod +x /usr/local/bin/bilidock-entrypoint

EXPOSE 8080
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/bilidock-entrypoint"]

CMD ["uvicorn", "app.main:app", "--app-dir", "/app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
