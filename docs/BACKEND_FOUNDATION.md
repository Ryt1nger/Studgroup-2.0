# SG-BE-001 — Backend foundation

## Scope and boundaries

Python 3.12; FastAPI API and separate idle worker share the application package.
HTTP routes and DTOs live in `api`, use cases in `application`, dependency
interfaces and errors in `domain`, SQLAlchemy persistence in `storage`.
External adapters are a documented boundary, not implemented. No registration,
Telegram, LK, SDO, AI, queue or live external integrations. No production schema.
Alembic revision 0001 initializes migration history; future ORM models must be
imported into migration metadata and accompanied by new revisions.

## Local startup

SG-BE-002.3 replaces the original PostgreSQL-only startup. Personal registration uses YDB exclusively. SG-BE-003 adds the private shared PostgreSQL catalog (migration 0002) and the personal YDB group selection (v0002). See [the YDB runbook](YDB_USER_STORAGE_RUNBOOK.md) for native integration tests and cloud preparation.

From repository root, with Docker Compose v2:

```sh
docker compose -f infrastructure/compose.backend.yml up -d --wait db ydb
docker compose -f infrastructure/compose.backend.yml build api
docker compose -f infrastructure/compose.backend.yml run --rm api alembic -c apps/api/alembic.ini upgrade head
docker compose -f infrastructure/compose.backend.yml run --rm api python -m studgroup_api.migrate_ydb
docker compose -f infrastructure/compose.backend.yml up -d --build --wait
curl -i http://127.0.0.1:8000/healthz
curl -i http://127.0.0.1:8000/readyz
curl -s http://127.0.0.1:8000/openapi.json
```

Swagger UI: http://127.0.0.1:8000/docs.
Local PostgreSQL is exposed only on loopback port 55432; trust authentication
is deliberately restricted to this synthetic development database/network.
Do not expose these ports, use shared networks, or reuse this configuration for
staging/production. Local Docker access and other local processes are trusted.
Stop with `docker compose -f infrastructure/compose.backend.yml down`.
Do not use `down -v` unless deliberately deleting this disposable test volume.

## Native setup and checks

```sh
python3.12 -m venv apps/api/.venv
source apps/api/.venv/bin/activate
python -m pip install --no-deps -r apps/api/requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e 'apps/api[dev]' -e apps/worker
python -m pip check
python apps/api/check_lock.py --dev
docker compose -f infrastructure/compose.backend.yml up -d db
# Start the separate loopback-only YDB test node as described in the YDB runbook.
export SG_ENVIRONMENT=test
export SG_YDB_ENDPOINT=grpc://127.0.0.1:2136
export SG_YDB_DATABASE=/local
export SG_DATABASE_URL=postgresql+psycopg://studgroup@127.0.0.1:55432/studgroup_test
alembic -c apps/api/alembic.ini upgrade head
alembic -c apps/api/alembic.ini check
python -m studgroup_api.migrate_ydb
ruff check --config apps/api/pyproject.toml apps/api apps/worker
mypy --config-file apps/api/pyproject.toml apps/api/check_lock.py apps/api/studgroup_api apps/worker/studgroup_worker
pytest -q apps/api/tests
python -m studgroup_api.export_openapi --check
uvicorn studgroup_api.main:create_app --factory --no-access-log
```

Worker: `python -m studgroup_worker.main`. It waits for SIGTERM/SIGINT; no
jobs or integrations are started. PostgreSQL integration tests are skipped if
the DSN is not set; CI always sets it. Run the above checks from the root.
Runtime and build dependencies are exactly pinned in apps/api/requirements.lock;
requirements-dev.lock extends it with test/lint/type-check tools. Docker uses the
runtime lock; CI and native development use the dev lock. Install in a fresh
virtual environment. No dependency resolution or isolated build downloads during
installation; pip check and check_lock.py verify versions and dependency closure.
When changing dependencies, resolve in a fresh environment against pyproject.toml,
review the complete pins (including platform markers and extras), update both
lock files and run full CI. These are version locks, not wheel hash locks;
Python/base-image digest pinning is outside scope. Linux Python 3.12 is the CI target.

## Configuration

- `SG_ENVIRONMENT`: local (default), test, staging, production.
- `SG_DATABASE_URL`: required PostgreSQL DSN, driver `postgresql+psycopg`.
  Local/test only permit loopback or Compose host db and database studgroup_test.
  Staging/production require explicit TLS certificate and hostname verification
  (`sslmode=verify-full`; supply trusted CA via `sslrootcert` if needed).
  No live Supabase connection is authorized or verified in this task.
- Supply secrets only via protected environment variables. No automatic .env
  loading, credentials or application database connection during OpenAPI export.

API creates one lazy connection pool per process; connections are validated,
sessions use explicit commit/rollback/close; pool and connection/statement timeouts
are bounded. Application startup does not run migrations. Readiness checks PostgreSQL connectivity and availability of the RANEPA catalog, and YDB connectivity plus exact schema metadata and sequential version/checksums. It does not check worker status.

## Contract and logging

GET /healthz and GET /readyz return HTTP 200 and exactly `{"status":"ok"}`
when successful. Readiness returns 503 when either PostgreSQL or YDB is unavailable or the YDB schema is not ready. Health does not connect to either database. All HTTP responses contain a fresh server UUID
in X-Request-ID; client correlation IDs are not trusted. Error envelope:
`{"error":{"code":"dependency_unavailable","message":"Database unavailable","request_id":"..."}}`.
Other stable codes: not_found, method_not_allowed, validation_error, http_error,
internal_error. No raw validation inputs, exception text or request payloads.
Structured logs contain event, timestamp, request ID, known route, status and
duration. Server failures (500/503 and startup/shutdown) produce a separate ERROR
record with a fixed error category and innermost application module/function/line
when available. No raw exception messages, exception class names, source text,
locals, chained tracebacks, headers, body, raw URLs, SQL parameters or DSNs are
included. Lifecycle failures are re-raised with generic messages. Driver/pool and
raw Uvicorn access logging are disabled at application startup; keep --no-access-log
for server startup as well. This is a safe logging API, not a sanitizer for arbitrary
future third-party logs; future adapters must use the same policy. Regression tests
exercise synthetic private data across actual ASGI requests and failure events.
HTTPX ASGITransport runs with explicit app lifespan in tests, avoiding deprecated
Starlette TestClient imports. Docker smoke still exercises real HTTP.

Export the contract as documented in packages/contracts/README.md. Changes
to API shape require review before frontend integration. CI checks the export,
lint, strict type checking, API tests, migrations, live PostgreSQL, isolated native YDB and Docker startup. CI also checks that no tracked or non-ignored untracked files were
created or modified. CI and local use synthetic test data only.
