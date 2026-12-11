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

From repository root, with Docker Compose v2:

```sh
docker compose -f infrastructure/compose.backend.yml up -d --build --wait
docker compose -f infrastructure/compose.backend.yml run --rm api alembic -c apps/api/alembic.ini upgrade head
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
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e 'apps/api[dev]' -e apps/worker
docker compose -f infrastructure/compose.backend.yml up -d db
export SG_ENVIRONMENT=test
export SG_DATABASE_URL=postgresql+psycopg://studgroup@127.0.0.1:55432/studgroup_test
alembic -c apps/api/alembic.ini upgrade head
alembic -c apps/api/alembic.ini check
ruff check --config apps/api/pyproject.toml apps/api apps/worker
mypy --config-file apps/api/pyproject.toml apps/api/studgroup_api apps/worker/studgroup_worker
pytest -q apps/api/tests
python -m studgroup_api.export_openapi --check
uvicorn studgroup_api.main:create_app --factory --no-access-log
```

Worker: `python -m studgroup_worker.main`. It waits for SIGTERM/SIGINT; no
jobs or integrations are started. PostgreSQL integration tests are skipped if
the DSN is not set; CI always sets it. Run the above checks from the root.
Direct dependencies are pinned in pyproject.toml; transitive dependency lock
and image digest pinning are not included in this foundation.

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
are bounded. Application startup does not run migrations. Readiness checks only
database connectivity, not migration revision or worker status.

## Contract and logging

GET /healthz and GET /readyz return HTTP 200 and exactly `{"status":"ok"}`
when successful. Readiness returns 503 when PostgreSQL is unavailable. Health
does not connect to PostgreSQL. All HTTP responses contain a fresh server UUID
in X-Request-ID; client correlation IDs are not trusted. Error envelope:
`{"error":{"code":"dependency_unavailable","message":"Database unavailable","request_id":"..."}}`.
Other stable codes: not_found, method_not_allowed, validation_error, http_error,
internal_error. No raw validation inputs, exception text or request payloads.
Structured logs contain event, timestamp, request ID, known route, status and
duration. Disable raw Uvicorn access logs as shown above.

Export the contract as documented in packages/contracts/README.md. Changes
to API shape require review before frontend integration. CI checks the export,
lint, strict type checking, API tests, migrations, live PostgreSQL and Docker
startup. CI and local use synthetic test data only.
