FROM node:24-bookworm-slim AS console
WORKDIR /web
COPY console/web/package.json console/web/package-lock.json ./
RUN npm ci
COPY console/web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MALLOC_ARENA_MAX=2
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock \
    && apt-get update && apt-get install -y --no-install-recommends libmagic1 gosu \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home kubot && mkdir /data && chown kubot:kubot /data
COPY . .
COPY --from=console /web/dist ./console/web/dist
ENV CONSOLE_HOST=0.0.0.0 KUBOT_DATA_DIR=/data MEMORY_DB_PATH=/data/memory.sqlite3 RAILWAY_VOLUME_MOUNT_PATH=/data
ENV KUBOT_CONFIG_PATH=/data/kubot_config.json
ENTRYPOINT ["sh", "/app/container-entrypoint.sh"]
CMD ["python", "-m", "kubot"]
