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
    && useradd --uid 10001 --create-home appuser
USER appuser
RUN python -c "from pathlib import Path; from studgroup import ranepa_browser, ranepa_ui; from studgroup_api.adapters import ranepa_registration; from studgroup_worker import main; assert all(Path(m.__file__).resolve().parent == Path('/app/apps/backend/src/studgroup') for m in (ranepa_browser, ranepa_ui))"
EXPOSE 8000
CMD ["uvicorn", "studgroup_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
