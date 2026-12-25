# Build the web UI.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Install the locked Python packages.
FROM python:3.13-slim AS packages
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
WORKDIR /srv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
# The app runs from app/, so the project itself does not need installing.
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.13-slim
WORKDIR /srv
ENV PATH=/srv/.venv/bin:$PATH PYTHONUNBUFFERED=1
# Take client addresses from X-Forwarded-For only when a proxy on a private network sent it.
ENV FORWARDED_ALLOW_IPS=127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10
COPY --from=packages /srv/.venv .venv
COPY app/ app/
# For python -m app.seed.
COPY data/restaurants.json data/dishes.json data/
COPY --from=web /web/dist web/dist
RUN useradd --system app
USER app
EXPOSE 8000
# One process, because the request limits are kept in memory. Order streams can last for
# minutes, so shutdown does not wait for them to end.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --timeout-graceful-shutdown 10"]
