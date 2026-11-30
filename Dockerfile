# ---- Build the React UI ----
FROM node:22.11-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Python app ----
FROM python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    FINDOC_IN_CONTAINER=true FINDOC_DATA_DIR=/data \
    LITELLM_LOCAL_MODEL_COST_MAP=True
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ backend/
COPY rules/ rules/
COPY prompts/ prompts/
COPY samples/ samples/
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist frontend/dist
# Pinned, checksum-verified OCR models, so the container never downloads at runtime.
ENV OCR_MODELS_DIR=/app/models OCR_MODEL_DOWNLOAD=false
RUN python -c "from pathlib import Path; from backend.adapters.ocr.models import ensure_models; \
    assert ensure_models(Path('/app/models')), 'OCR model download failed'"
RUN useradd --create-home --uid 1000 findoc && mkdir -p /data && chown findoc /data
USER findoc
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["findoc"]
