# syntax=docker/dockerfile:1

# The agents service, private to the Compose network (the backend calls it at http://agents:8000):
#   docker build -t clarix-agents .
# Configuration comes only from the environment at run time (see .env.example); no secrets are baked in.
# Run exactly one container with one worker: the background agents and the Redis listener live in-process,
# so a second copy would run every agent twice.

FROM ghcr.io/astral-sh/uv:0.9 AS uv

FROM python:3.12-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so code changes reuse this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim-bookworm AS runtime
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=8000
RUN useradd --system --uid 10001 --no-create-home clarix
WORKDIR /app
COPY --from=build --chown=clarix:clarix /app/.venv ./.venv
USER clarix
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=4)"
# 0.0.0.0 so other containers can reach it (run() binds 127.0.0.1 for local development).
CMD ["sh", "-c", "exec uvicorn clarix_agents.main:app --host 0.0.0.0 --port \"$PORT\" --workers 1 --proxy-headers"]
