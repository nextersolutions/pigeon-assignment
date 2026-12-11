# One image for app, simulator and tests. python:3.12-slim and the uv image are official,
# free and multi-arch (linux/amd64 + linux/arm64), so this builds natively on Apple Silicon.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first (cached layer), then the project itself.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project
COPY src ./src
COPY tests ./tests
RUN uv sync --frozen

EXPOSE 8000
CMD ["uvicorn", "pigeon.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
