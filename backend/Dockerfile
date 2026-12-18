FROM python:3.12-slim-bookworm AS dependencies
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.9,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-cache --no-install-project

FROM dependencies AS catalog
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.9,source=/uv,target=/bin/uv \
    uv sync --locked --extra catalog --no-dev --no-cache --no-install-project
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers HOME=/tmp
RUN playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /opt/browsers && rm -rf /var/lib/apt/lists/*
COPY --chown=10001:10001 . .
USER 10001:10001

FROM dependencies AS backend
COPY --chown=10001:10001 . .
USER 10001:10001
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2"]
