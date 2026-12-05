# syntax=docker/dockerfile:1.7

# Stage 1: Build compiled React + Vite observability bundle (D3.6)
FROM node:20-bookworm-slim@sha256:2cf067cfed83d5ea958367df9f966191a942351a2df77d6f0193e162b5febfc0 AS frontend-builder

WORKDIR /frontend

COPY src/frontend/package.json src/frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci

COPY src/frontend/ ./
RUN npm run build


# Digest-pinned uv binary provider
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv-bin


# Stage 2: Base Python 3.12 runtime environment with locked production wheels (--no-dev)
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS python-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH="/app/src"

WORKDIR /app

COPY --from=uv-bin /uv /uvx /usr/local/bin/

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY README.md ./
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

COPY alembic.ini ./
COPY datasets/ ./datasets/
COPY reports/ ./reports/
COPY --from=frontend-builder /frontend/dist ./src/frontend/dist


# Stage 3: Test target including pinned dev/test suite dependencies
FROM python-base AS tester

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --extra dev
COPY tests/ ./tests/

CMD ["pytest", "-v"]


# Stage 4: Production runtime image (--no-dev, API + static React console on :8000)
FROM python-base AS runtime

EXPOSE 8000

HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=12 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2)"]

CMD ["python", "-m", "apms.main", "serve", "--host", "0.0.0.0", "--port", "8000"]
