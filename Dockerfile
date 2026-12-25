FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim-trixie AS dependencies
COPY backend/requirements.lock /tmp/requirements.lock
RUN python -m venv /opt/hub && /opt/hub/bin/pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.lock

FROM python:3.14-slim-trixie
RUN groupadd --system --gid 10001 hub \
    && useradd --system --uid 10001 --gid hub --no-create-home hub \
    && install -d -m 0700 -o hub -g hub /data
WORKDIR /app
COPY --from=dependencies /opt/hub /opt/hub
COPY backend/ backend/
COPY --from=frontend /build/dist frontend/dist
ENV PATH="/opt/hub/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HUB_CONTAINER=1 TMPDIR=/data SQLITE_TMPDIR=/data
USER hub
EXPOSE 8080
CMD ["uvicorn", "backend.app:create_app", "--factory", "--host", "", "--port", "8080", "--no-access-log"]
