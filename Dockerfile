# syntax=docker/dockerfile:1
#
# One image definition for the API and the background worker.
#   runtime (default, last stage) - production-shaped image, no test tooling
#   dev                           - adds pytest/httpx for hot-reload development
# The browser frontend is static HTML/JS served by FastAPI, so it needs no
# separate Node.js build or container.

FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Native libraries for PaddlePaddle (libgomp), OpenCV (libglib, libGL from the
# opencv-contrib build PaddleOCR installs).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 \
        libglib2.0-0 \
        libgl1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Only the worker needs the optional CPU land-cover inference runtime.
ARG LAND_COVER_ML=false
COPY requirements-ml.txt .
RUN if [ "$LAND_COVER_ML" = "true" ]; then \
        pip install -r requirements-ml.txt --index-url https://download.pytorch.org/whl/cpu; \
    fi

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini
COPY data ./data
COPY scripts ./scripts

# Private source documents, generated artifacts and model weights live in
# named volumes mounted at these paths (see docker-compose.yml).
RUN mkdir -p /var/lib/aranyasetu/private_uploads /var/lib/aranyasetu/models

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready')"

CMD ["sh", "-c", "python -m scripts.migrate && uvicorn app.main:app --host 0.0.0.0 --port 8000"]


FROM base AS dev
COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
CMD ["sh", "-c", "python -m scripts.migrate && uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir app"]


FROM base AS runtime
