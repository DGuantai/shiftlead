# syntax=docker/dockerfile:1.7
# Build context: shopfloor/ (see compose.yaml).

FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM python:3.12-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first, so source edits don't invalidate this layer.
COPY pyproject.toml uv.lock ./
COPY common/pyproject.toml common/
COPY api/pyproject.toml api/
COPY worker/pyproject.toml worker/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package shopfloor-api

COPY common/src common/src
COPY api/src api/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package shopfloor-api

FROM python:3.12-slim AS runtime
RUN groupadd --system --gid 10001 shopfloor \
 && useradd --system --uid 10001 --gid shopfloor --no-create-home --shell /usr/sbin/nologin shopfloor
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --chown=root:root migrations /app/migrations
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "shopfloor_api"]
