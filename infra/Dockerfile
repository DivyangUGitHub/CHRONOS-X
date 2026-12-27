# One image for the API and the worker: `docker run IMAGE worker` starts the worker.
FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npx vite build

FROM python:3.12.7-slim-bookworm AS build
RUN pip install --no-cache-dir uv==0.14.0
WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12.7-slim-bookworm
# LightGBM and XGBoost need the OpenMP runtime.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* && useradd --uid 10001 --no-create-home chronos \
    && mkdir -p /app/data && chown chronos /app/data
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY src/ src/
COPY migrations/ migrations/
COPY configs/ configs/
COPY alembic.ini pyproject.toml ./
COPY --from=web /web/dist apps/web/dist
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app/src PYTHONUNBUFFERED=1
USER chronos
VOLUME /app/data
EXPOSE 8000
HEALTHCHECK CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
ENTRYPOINT ["chronos"]
CMD ["api", "--host", "0.0.0.0"]
