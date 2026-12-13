# Agent 04 — SG-BE-003: Academic group implementation

Scope: approved PR #14, from integration base ba07a77a6a244859e990a3c6e9e617193df1dca8.
The exact shared interface checkpoint is
`1b0e2045b49dbc40cda49d9dcfc76b3f6ddd54e0`.
See [shared interfaces](SG-BE-003_SHARED_INTERFACES.md) and
[approved proposal](SG-BE-003_ACADEMIC_GROUP_PROPOSAL.md).

## API and selection
- Protected GET /registration/institutions returns enabled institutions, initially RANEPA.
- PUT /registration/academic-group takes strict institution_id/group_code.
  Syntax normalization is NFC, uppercase, Zs whitespace collapse, canonical length
  1–64; only approved Cyrillic/Latin letters, ASCII digits and separators. This is
  not a claim that the university has a real group with that code.
- Required-nullable academic_group is in the single RegistrationStateResponse;
  step university_account follows a confirmed selection. No membership,
  privileges, chat/bot connection, university credentials, completion or product access.
- A saved name can be edited without rewinding progress; group selection version
  remains 1. Repeat of the same normalized key is idempotent and reads YDB alone.
  Different selection is a step conflict; no group change or deletion.
- Existing origin/gate/cookie/context handling, private logging and no-store
  headers are reused. Error responses and aliases do not redirect or disclose input.

## Persistence and failure model
PostgreSQL Alembic revision 0002_academic_groups, down_revision 0001_foundation:
private studgroup_product institutions + academic_groups. Unique (institution_id,
normalized_group_code) under C collation. Seed RANEPA. Initial status
pending_chat_connection, no creator or personal columns. Existing status is not
changed by create-or-get. Private namespace and explicit revocation of frontend
roles where present; do not expose this schema through the Supabase Data API.
Deployment role grants, production RLS/security policy and endpoint/credentials
are not configured in this task. No live database used.

Admission checks active session and the user's current progress in a YDB
transaction; PostgreSQL commits shared catalog create-or-get under READ COMMITTED
(INSERT ON CONFLICT DO NOTHING, then separate SELECT of winner); only then
a second YDB serializable transaction rechecks session/context/progress and
atomically inserts selection plus advances next_step. No PG transaction inside
a YDB callback; no distributed atomicity claim. If PG commit is unknown, no YDB
selection is written. If YDB aborts or has an unknown commit after PG commits,
the group may exist without a personal selection. Never compensate by deleting
shared catalog rows. Retry same key or restore state resolves uncertainty.
The 8s request budget is a monotonic target with capped YDB phase deadlines
and bounded PG pool/connect/SQL/lock settings; it is not a guaranteed wall-clock
HTTP cutoff. No outer saga retries or nested SDK retry helpers.

## YDB migration and rollout
Immutable manifest of sequential checksums:
- v0001 original registration identity bytes/checksum unchanged.
- v0002_registration_academic_groups: single personal selection per user,
  group UUID and natural key, immutable version 1 and timestamp.

Run the existing isolated migrator after Alembic upgrade and before API startup.
The ledger must be a contiguous exact prefix; before adding a version verify
all recorded metadata and verify new tables have exact metadata and no
application rows; recover partially created empty DDL idempotently. Never
recreate a missing table from a recorded migration; incompatible schema or
ledger blocks readiness. Latest expected schema + ledger required at runtime.
Supports additive row tables with ordered composite primary keys and supported
primitive types, so later agents can supply versioned DDL without another
runner. Only Agent 00/04 registers new versions in the manifest and wires
common routes and transitions after review. One operator only. No destructive
YDB downgrade; rollback requires a compatible versioned application with gate
closed. Alembic downgrade is authorized only in disposable CI, not a live
catalog with references.

## Reproduction
Use documented isolated PostgreSQL/YDB startup, then:
```sh
alembic -c apps/api/alembic.ini upgrade head
python -m studgroup_api.migrate_ydb
pytest -q apps/api/tests
python -m studgroup_api.export_openapi --check
cd apps/web
npm run contracts:check
npm run type-check
npm test
```
The backend workflow also initializes a fresh v1 local YDB, inserts one
synthetic v1 identity, exercises partial v2 DDL recovery, checks the v1
checksum and row are preserved, and checks that a recorded missing table
fails closed. The preflight script is not a production tool and only runs
against a fresh disposable test node. The integration CI uses native YDB
and PostgreSQL; commit fault injection simulates lost acknowledgement before
and after real commits, not a physical network partition.

Frontend changes are limited to generated types and minimal baseline decoder/
controller compatibility (a later step is treated as saved, not as name entry).
No step-2/3 UI or other agent-owned screen/controller integration. Agent 00
and frontend owners integrate the new screens against this contract.
