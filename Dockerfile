FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Create non-root user
RUN useradd --create-home --shell /bin/bash appuser

COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
COPY scripts ./scripts

RUN pip install --upgrade pip && \
    pip install . && \
    python scripts/generate_data.py && \
    python scripts/train_baseline.py && \
    python -c "from triage_app.api.app import app; from triage_app.api.routes_ui import STATIC_DIR; assert (STATIC_DIR / 'index.html').exists()" && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health')" || exit 1

CMD ["sh", "-c", "uvicorn triage_app.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
