FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Pillow is built from the fixed upstream source archive until 13.1.0 is
# published on PyPI (GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940).
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc zlib1g-dev libjpeg-dev \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Production-only dependencies. Blueprint 5.1: "Stage 2 (production)...
# Smaller production image, no test frameworks or dev tools in
# production." requirements-dev.txt is installed in a later stage that
# builds FROM this one, never the other way around, so a stage derived
# from *this* stage's /opt/venv can never end up with pytest/ruff/mypy
# baked in.
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Bake the locked fastembed model into the image so production never needs
# outbound HuggingFace access at startup (Blueprint 2.2 / Phase 6). The
# model name comes from the same constant the runtime uses (R-101).
FROM builder AS model-cache

ENV FASTEMBED_CACHE_PATH=/opt/fastembed_cache

COPY app ./app
RUN python -c "from app.shared.constants import EMBEDDING_MODEL_NAME; from fastembed import TextEmbedding; TextEmbedding(model_name='sentence-transformers/' + EMBEDDING_MODEL_NAME, cache_dir='/opt/fastembed_cache')" \
    && test -d /opt/fastembed_cache

FROM python:3.12-slim AS production

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PATH="/opt/venv/bin:$PATH"
ENV FASTEMBED_CACHE_PATH=/opt/fastembed_cache
ENV HF_HUB_OFFLINE=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libjpeg62-turbo zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
COPY --from=model-cache /opt/fastembed_cache /opt/fastembed_cache
COPY app ./app

EXPOSE 3001

CMD ["gunicorn", "app.server:app", "-k", "uvicorn.workers.UvicornWorker", "--bind", "0.0.0.0:3001"]

FROM builder AS dev-builder

# Layers dev/test tooling (pytest, ruff, mypy, pre-commit,
# detect-secrets, pip-audit) on top of the same venv used above — but
# only for images built from *this* stage onward. `production` above
# already finished copying its slimmer venv before this stage exists.
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt

FROM dev-builder AS development

COPY . .

EXPOSE 3001

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "3001", "--reload"]
