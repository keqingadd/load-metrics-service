# 两阶段：builder 只装依赖，runtime 不带 pip 缓存与编译残留
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install -U pip \
 && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12-slim
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8100 \
    DB_PATH=/app/db/load.db \
    SOURCE_CSV=/app/data/raw/load_hourly.csv \
    ETL_INTERVAL_SECONDS=300

RUN useradd -m -u 10001 appuser
WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY app ./app
COPY scripts ./scripts
COPY data/raw/load_hourly.csv ./data/raw/load_hourly.csv

# 数据目录单独给非 root 用户写权限；DB 放在 /app/db，方便挂卷而不遮住镜像里的 CSV
RUN mkdir -p /app/db && chown -R appuser:appuser /app

USER appuser
EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=3s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=2).status == 200 else 1)"

# main() 先跑一次 ETL 再起 uvicorn，所以容器起来就是"有数据可查"的状态
CMD ["python", "-m", "app.main"]
