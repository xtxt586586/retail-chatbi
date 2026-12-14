FROM ghcr.io/astral-sh/uv:0.11.26 AS uv
FROM python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend:/app PATH=/app/.venv/bin:$PATH
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --group lite --no-install-project
COPY backend backend
COPY warehouse warehouse
COPY scripts scripts
COPY tests tests
COPY eval eval
CMD ["uvicorn", "retail_chatbi.api.main:app", "--host", "0.0.0.0", "--proxy-headers"]
