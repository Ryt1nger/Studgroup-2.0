FROM node:22.16.0-bookworm-slim AS web
WORKDIR /build/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/ ./
COPY packages/contracts/openapi.json /build/packages/contracts/openapi.json
RUN npm run contracts:check && npm run build

FROM python:3.12.10-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/api /app/apps/api
COPY apps/worker /app/apps/worker
RUN python -m pip install --no-cache-dir --no-deps -r /app/apps/api/requirements.lock \
    && python -m pip install --no-cache-dir --no-build-isolation --no-deps /app/apps/api /app/apps/worker \
    && python -m pip check \
    && python /app/apps/api/check_lock.py \
    && useradd --uid 10001 --create-home appuser
COPY infrastructure/render/staging_gateway.py /app/staging_gateway.py
COPY --from=web /build/apps/web/dist /app/web
USER appuser
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn staging_gateway:create_gateway --factory --host 0.0.0.0 --port ${PORT:-10000} --no-access-log"]
