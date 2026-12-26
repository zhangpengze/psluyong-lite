FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    DATA_DIR=/app/data \
    FLASK_APP=server.wsgi:app

WORKDIR /app

# Pillow 生成缩略图需要 libjpeg / zlib；其余依赖都是纯 Python
RUN apt-get update && apt-get install -y --no-install-recommends \
        libjpeg62-turbo zlib1g curl tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server ./server
COPY bot ./bot
COPY core ./core
# 只带运维脚本：密钥轮换要在容器内能跑（docker compose exec server python scripts/rotate_secrets.py）。
# 开发探针（probe_*/shot_*/verify_*）不进镜像，.dockerignore 里整体排除了 scripts/。
COPY scripts/rotate_secrets.py ./scripts/rotate_secrets.py
COPY scripts/preflight_check.py ./scripts/preflight_check.py

# 非 root 运行
RUN useradd -m -u 1000 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health/ready || exit 1

CMD ["python", "-m", "server.run"]
