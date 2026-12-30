# syntax=docker/dockerfile:1
# ---- Stage 1: build the web UI (Node 26) ----
FROM node:26-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: runtime ----
FROM python:3.14-slim
LABEL org.opencontainers.image.source="https://github.com/dukegoose/elestash"
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" \
    ELESTASH_DATA_DIR=/data ELESTASH_HOST=0.0.0.0 ELESTASH_PORT=27246 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend ./backend
COPY THIRD_PARTY_NOTICES.md ./
COPY --from=web /web/dist ./frontend/dist
RUN useradd --system --uid 1000 --create-home elestash && mkdir /data && chown elestash:elestash /data
USER elestash
VOLUME /data
EXPOSE 27246
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:27246/health', timeout=4).read()"]
CMD ["python", "-m", "backend.main"]
