# syntax=docker/dockerfile:1

FROM python:3.13-slim AS base

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Install dependencies first so they're cached separately from app code changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY webhook2rabbitmq ./webhook2rabbitmq
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

FROM base
WORKDIR /app

RUN useradd --create-home --uid 1000 appuser

COPY --from=builder --chown=appuser:appuser /app /app
ENV PATH="/app/.venv/bin:${PATH}"

# Spool directory for CloudEvents queued while RabbitMQ is unreachable.
# Mount a volume here (e.g. `docker run -v webhook2rabbitmq-data:/data ...`)
# so spooled events survive container restarts; otherwise anything queued
# while RabbitMQ is down is lost if the container is recreated.
ENV WEBHOOK2RABBITMQ_STORAGE__DATA_DIR=/data
RUN mkdir -p /data && chown appuser:appuser /data
VOLUME ["/data"]

# Mount a config.yaml here to define routes; see config.example.yaml.
# WEBHOOK2RABBITMQ_CONFIG_FILE can point elsewhere if you'd rather not use
# this default path (e.g. keep routes purely in env vars via WEBHOOK2RABBITMQ_ROUTES).
ENV WEBHOOK2RABBITMQ_CONFIG_FILE=/app/config.yaml

ENV WEBHOOK2RABBITMQ_SERVER__HOST=0.0.0.0 \
    WEBHOOK2RABBITMQ_SERVER__PORT=8000

USER appuser
EXPOSE 8000

CMD ["python", "-m", "webhook2rabbitmq"]
