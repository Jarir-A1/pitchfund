# syntax=docker/dockerfile:1.7
# PitchFund API (Flask on gunicorn) and background worker (same image). Python 3.12, dependencies pinned by uv.lock.
#
# Two stages keep the image small (it is pushed to Amazon ECR and pulled by small servers):
#   build  installs the dependencies and downloads the embedding model
#   run    copies only the finished virtual environment and the model, nothing else
# The uv download cache lives in a BuildKit cache mount, so it never ends up inside the image.

FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra s3 --no-install-project
# Download the local embedding model at build time, so the server never sends student text
# anywhere for indexing (IR 2.4.6, NFR11) and starts without a network download.
RUN /app/.venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/models')"


FROM python:3.12-slim AS run
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    EMBEDDING_CACHE_DIR=/app/models \
    STORAGE_LOCAL_DIR=/app/data/uploads \
    # Fewer malloc arenas: a threaded Python process then keeps far less idle memory, which
    # matters on a 1 GB server (AWS t3.micro).
    MALLOC_ARENA_MAX=2 \
    # Only read on AWS Lambda (ignored everywhere else): where the adapter finds the API.
    AWS_LWA_PORT=8000 \
    AWS_LWA_READINESS_CHECK_PATH=/api/health

# Lambda-ready: the AWS Lambda Web Adapter lets this same image run on AWS Lambda behind API
# Gateway. Lambda starts it as an extension; on EC2, Docker or a laptop it is never started.
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.0.0 /lambda-adapter /opt/extensions/lambda-adapter

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /app/data/uploads \
    && chown -R app:app /app/data

WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# The model folder must be writable by the app user (fastembed keeps small lock files there).
COPY --from=build --chown=app:app /app/models /app/models
COPY --chown=app:app . .
# Strip Windows line endings in case the script was saved on Windows, then make it executable.
RUN sed -i 's/\r$//' /app/docker-entrypoint.sh && chmod +x /app/docker-entrypoint.sh
USER app

EXPOSE 8000
# The health check suits the api role; compose files give the worker its own check.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS "http://localhost:${PORT:-8000}/api/health" || exit 1
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["api"]
