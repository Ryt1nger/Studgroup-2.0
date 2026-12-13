# SG-BE-002.3 — YDB User Storage: operations and test runbook

## Scope and approval

Storage design approved at 7ac561189709bf7b5663256d0b22d44a9a4cdce0.
Owner confirms migration 0002 was not applied to any persistent environment;
infra confirms it was never applied on the permanent stand. Prior disposable
test volumes containing that old revision must not be reused. No historical
data is copied. Old StudGroup databases are not touched.

Personal registration data exclusively uses the official YDB SDK; SQLAlchemy/Alembic
serve only the PostgreSQL product catalog. SG-BE-003 adds the private institution/group
catalog, with personal selection and progress still only in YDB. No user/identity/session/profile
table in PostgreSQL. The active OpenAPI includes the approved step 2 contract.
Registration remains disabled except the explicit synthetic test gate.

## Local isolated startup

From repository root, with Docker and the existing Python 3.12 environment:

```sh
docker compose -f infrastructure/compose.backend.yml up -d --wait db ydb
docker compose -f infrastructure/compose.backend.yml build api
docker compose -f infrastructure/compose.backend.yml run --rm api python -c 'import ydb; d=ydb.Driver(endpoint="grpc://ydb:2136", database="/local", credentials=ydb.AnonymousCredentials()); d.wait(timeout=90, fail_fast=False); d.stop()'
docker compose -f infrastructure/compose.backend.yml run --rm api alembic -c apps/api/alembic.ini upgrade head
docker compose -f infrastructure/compose.backend.yml run --rm api python -m studgroup_api.migrate_ydb
docker compose -f infrastructure/compose.backend.yml up -d --build --wait
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/readyz
```

Compose uses official YDB local image pinned to 26.2.1.16; in-memory
disposable disks and no external YDB port. API connects to grpc://ydb:2136,
/local. Do not copy these settings to production. If recreating the old
disposable PostgreSQL volume, identify it first and explicitly confirm
it contains only synthetic data. Never run down -v against external data.
The readiness endpoint returns 503 until both DBs and the expected YDB
schema are ready. Gate disabled does not bypass readiness. /healthz
does not depend on either database.

For host-side tests, CI runs another local node, hostname localhost,
loopback bind 127.0.0.1:2136 and /local. Set SG_ENVIRONMENT=test,
SG_DATABASE_URL to the isolated PG DSN, SG_YDB_ENDPOINT=grpc://127.0.0.1:2136
and SG_YDB_DATABASE=/local. Apply Alembic and YDB migrations, then
pytest -q apps/api/tests. SG_GATEWAY_SOURCE points to the reviewed
gateway from PR #7 if not present in the checkout. CI requires every
integration scenario, no skips. Test signing keys are injected only
by synthetic fixtures. For browser tests use the agreed HTTPS harness
and both DBs on the private network; add SG_YDB_ENDPOINT=grpc://ydb:2136
and SG_YDB_DATABASE=/local to the test gateway and initialize YDB schema
before readiness. No frontend or live infrastructure changes here.

## New cloud YDB (instructions only; not executed)

Do not use the legacy endpoint, database path, credentials or resources.
Do not create a cloud database or attach Render until owner approval of
organization/project, region, data residency/processing terms, cost,
service identity, permissions and TLS. Obtain exact gRPC endpoint and
absolute database path for the approved **new** database from its
management console. Reserve a dedicated database/namespace for
StudGroup 2.0 user data only. Do not expose it directly to the browser.

Future server configuration (placeholders, not secrets):

```dotenv
SG_ENVIRONMENT=staging
SG_DATABASE_URL=<new shared PostgreSQL DSN with sslmode=verify-full>
SG_YDB_ENDPOINT=grpcs://<approved-new-ydb-host>:2135
SG_YDB_DATABASE=/<approved-new-database-path>
SG_YDB_ACCESS_TOKEN=<explicit short-lived access token>
SG_REGISTRATION_TEST_ENABLED=false
```

The adapter uses explicit AccessTokenCredentials, no ambient cloud
credential discovery. Provide credentials through the secret manager,
never Git, frontend, screenshots or shell history. If a custom CA is
needed, mount the trusted CA read-only and set SG_YDB_CA_FILE to its
path; otherwise SDK default TLS trust applies. Verify hostname/TLS and
use a least-privilege runtime principal (read/write required tables,
no DDL); a separate migration principal with narrowly scoped DDL rights.
An access token is short-lived; automated service-account credential
refresh/rotation and the exact cloud authentication method must be
approved and implemented/verified before live operation. Do not use
long-lived secrets or disable verification. Current migration CLI
intentionally refuses staging/production; cloud schema bootstrap
requires separate operator approval and a controlled reviewed migration
operation using the versioned schema. No automatic DDL on startup.
After future authorized schema setup, verify both readiness probes
and version/checksum before any live feature enablement. Registration
gate remains closed in staging/production even with both DBs healthy.

## Schema and rollback

Versioned YQL is packaged under studgroup_api/storage/ydb_migrations.
v0001 creates seven row tables; v0002 adds one personal selection table, no TTL or secondary indexes. Key columns
are NOT NULL; all other columns are nullable at storage level for row
table compatibility, with strict adapter invariants for mandatory
values. Only display_name and revoked_at may be missing in valid data.
The schema runner validates exact column types, nullability, PK and
indexes/TTL, then records each sequential immutable version and its SHA-256 checksum.
It validates a contiguous ledger prefix and recovers only unrecorded empty DDL.
Recorded missing tables and checksum drift fail closed; no destructive recovery.
See [SG-BE-003 implementation](SG-BE-003_IMPLEMENTATION.md).
Migration CLI is for isolated DBs and one operator at a time. Discovery can succeed before the local storage pools bind; the explicit local migration command retries only this specific startup refusal, with a fixed maximum of ten attempts, and never retries arbitrary DDL failures.
Do not use old PostgreSQL registration code for rollback after transition;
gate closed, restore a compatible YDB-aware build instead. No
automated delete/TTL of proof ledger.

## Transaction guarantees

Application calls one native serializable read/write transaction per
attempt; no SDK retry_operation/retry_tx helper inside this loop. Each
attempt re-reads identity, proof, cookie and context, with a shared
three-second budget and at most three attempts. Only confirmed conflicts
are retried; unknown commit/transport/timeout is 503 with no cookie and
no reissuance. Ambiguous commit is exercised by controlled fault injection
before and after a real commit in the isolated integration tests, not by
a real network partition. Missing/corrupt references fail closed. No SDK,
driver or request secrets in logs. No production validation is claimed.
