FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/backend/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app/backend

# Dependencies only; the source is bind-mounted at /app by docker-compose.yml.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
