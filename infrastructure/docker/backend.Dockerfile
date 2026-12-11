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
USER appuser
EXPOSE 8000
CMD ["uvicorn", "studgroup_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
