FROM node:22.16.0-bookworm-slim AS web
WORKDIR /build/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/ ./
COPY packages/contracts/openapi.json /build/packages/contracts/openapi.json
ARG SG_WEB_BUILD_MODE=production
RUN case "$SG_WEB_BUILD_MODE" in production|registration-pilot) ;; *) exit 1 ;; esac \
    && npm run contracts:check && npm run build -- --mode "$SG_WEB_BUILD_MODE"

FROM python:3.12.10-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/backend/src/studgroup/ /app/apps/backend/src/studgroup/
ENV PYTHONPATH=/app/apps/backend/src
COPY apps/api /app/apps/api
COPY apps/worker /app/apps/worker
RUN python -m pip install --no-cache-dir --no-deps -r /app/apps/api/requirements.lock \
    && python -m pip install --no-cache-dir --no-build-isolation --no-deps /app/apps/api /app/apps/worker \
    && python -m pip check \
    && python /app/apps/api/check_lock.py \
    && useradd --uid 10001 --create-home appuser \
    && (getent group 1000 >/dev/null || groupadd --gid 1000 rendersecrets) \
    && usermod -g 1000 -a -G 1000 appuser
COPY infrastructure/render/staging_gateway.py /app/staging_gateway.py
COPY --from=web /build/apps/web/dist /app/web
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/studgroup-browsers
RUN python -m playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /opt/studgroup-browsers \
    && rm -rf /var/lib/apt/lists/*
USER 10001:1000
RUN python -c "from pathlib import Path; from studgroup import ranepa_browser, ranepa_ui; from studgroup_api.adapters import ranepa_registration; from studgroup_worker import main; assert all(Path(m.__file__).resolve().parent == Path('/app/apps/backend/src/studgroup') for m in (ranepa_browser, ranepa_ui))"
EXPOSE 10000
CMD ["sh", "-c", "if [ \"$SG_STAGING_RELEASE_9\" = true ]; then python -m studgroup_api.staging_release || exit 1; elif [ \"$SG_STAGING_INITIALIZE_SCHEMA\" = true ]; then python -m studgroup_api.staging_initialize || exit 1; fi; exec uvicorn staging_gateway:create_gateway --factory --host 0.0.0.0 --port ${PORT:-10000} --no-access-log"]
