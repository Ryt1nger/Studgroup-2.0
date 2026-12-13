# Agent 04 | SG-BE-003 — Academic group
## Architecture proposal — approval required

Base: `ba07a77a6a244859e990a3c6e9e617193df1dca8`, integration PR #8, branch chore/integration-registration-ydb.
Task branch: backend/agent-04-academic-group. Scope: step 2 only.
This file is a proposal, not the canonical OpenAPI or an executable migration.
No changes to shared code, existing schemas, frontend, CI, or other branches at this stage.
Owner assignment supersedes earlier chat role: Agent 04.

## 1. Baseline and boundaries

Reviewed README, AGENTS.md, DEVELOPMENT_RULES, ARCHITECTURE, REGISTRATION_FLOW,
REGISTRATION_IDENTITY_CONTRACT, YDB_USER_STORAGE_RUNBOOK, active registration API,
domain/transaction port, YDB store/repository/schema runner, PostgreSQL Database,
Alembic metadata and existing frontend controller on the fixed base.

RANEPA only at launch; the institution is preselected by UI. Backend validates
the stable institution identifier independently. Academic groups are shared
product entities; the personal selection belongs exclusively to YDB. Group
code does not prove enrollment, membership, consent or university-account
ownership. The first student has exactly the same privileges as every student.
Step 2 creates a group if needed; it does not create verified membership,
assign admin/owner, link a chat, check LK, collect credentials, grant access or
finish registration. No external Telegram/university/schedule calls, no live
data, no cloud resources. The current synthetic-only gate stays closed outside
test. No additional auth mechanism, no second registration controller.

## 2. Proposed public API (API-relative paths; /api at gateway)

All operations use existing RegistrationRoute, RegistrationService session
validation, cookie __Host-sg_registration and X-Registration-Session-ID.
Use existing error envelope, request ID, no-store including error/alias
responses, trailing slash 404 (no redirect), existing HTTPS origin rules
and strict JSON/body size rules for PUT. Require both cookie and context;
unknown/expired/revoked session and mismatch retain existing 401/409
precedence. No Set-Cookie on these operations, successful or failed.
No user_id, session ID, role, group ID or status accepted in the JSON body.
User and session are derived from verified cookie/context only.

### GET /registration/institutions (listRegistrationInstitutions)

200 JSON:

    {"institutions":[{"id":"ranepa","name":"РАНХиГС"}]}

Return only enabled supported institutions, deterministic id order.
No search query, no pagination for the current one-item directory.
Protected by active registration session even before name is saved;
no personal or group details. RANEPA is the sole initial seed.
The institution identifier is a stable string slug (not translated name).
Future institutions require separately approved migrations/configuration.

### PUT /registration/academic-group (saveRegistrationAcademicGroup)

Strict JSON object (additional properties forbidden):

    {"institution_id":"ranepa","group_code":"demo-01.2"}

institution_id: string, 1..32 ASCII characters, exact known identifier;
no client-chosen institution creation, no implicit fallback for invalid ID.
group_code: string, raw length 1..128 code points, canonical length 1..64.
No group list, separate arbitrary group lookup or public group-existence
probe. The internal create-or-get is the lookup and persistence operation.
First successful save requires current next_step=academic_group and a valid
saved name. Same normalized key on an already saved selection returns the
current state without changing the selection, timestamps, role, cookie or
progress. Different key after selection returns 409. This is a proposed
first-successful-selection-wins policy until an explicit group-change flow is
approved. The service must not reset a later step or silently replace a choice.
Response 200 for both create and existing; no created_by_me, membership count,
status of other users, Telegram chat identifiers or creator flag.

Example response, all identifiers synthetic:

    {
      "user_id":"00000000-0000-4000-8000-000000000001",
      "registration_session_id":"00000000-0000-4000-8000-000000000002",
      "display_name":"Synthetic Student",
      "academic_group":{
        "id":"00000000-0000-4000-8000-000000000003",
        "institution_id":"ranepa",
        "group_code":"DEMO-01.2"
      },
      "next_step":"university_account",
      "registration_complete":false,
      "access_scope":"registration",
      "session_expires_at":"2026-12-13T12:00:00Z"
    }

### Shared state extension — Agent 00 approval required

Proposed optional-at-migration, then required-nullable academic_group:
null before step 2 succeeds; object above after successful selection.
All existing operations returning RegistrationStateResponse (auth/state/profile)
return the same consistent field. Existing fields remain; proposed new enum
value university_account is a handoff to step 3 only, not a declaration that
LK has been saved or verified. Agent 00 and Agent 05 must confirm exact enum
name, DTO and monotonic step transitions; Agent 00 coordinates frontend.
GET /registration/state and fresh auth restore the confirmed selection in YDB,
with no cookie-only bootstrap. A reload without context still needs the
existing fresh signed initData handshake. Old same-context responses must
not overwrite new-context frontend state.

The base YDB repository currently permits only display_name/academic_group
and its save_name path resets next_step to academic_group. Shared update must
preserve name editing semantics but never regress progress after a saved group:
update only display_name/updated_at after step 1, keep later step and selection.
No group save can operate before a valid name. Do not fork the existing DTO,
session validator, transaction runner, router or frontend controller.
This is a blocking shared-contract change, not authorized by the proposal alone.

### Proposed errors

Reuse fixed existing codes/statuses (401 session_invalid, 409
session_context_mismatch, 403 origin_not_allowed, 413 request_too_large,
415 unsupported_media_type, 422 validation_error, 503 registration_disabled
or dependency_unavailable, 500 internal_error).
New proposed codes, static messages:
- 422 institution_not_supported — well-formed but unknown/disabled institution.
- 422 academic_group_code_invalid — unsupported syntax/length after normalization.
  Transport/DTO shape errors remain validation_error.
- 409 registration_step_conflict — wrong step, name not saved, or conflicting
  personal selection (no replacement). Re-read state; not a context mismatch.
- 409 academic_group_unavailable — archived/unselectable group (no reset).
Error bodies contain no user-supplied values, group codes, other users or DB details.
No active OpenAPI changes or generated types until Agent 00 approves names/shapes.

## 3. Group code normalization (candidate policy v1, not an official university format)

No authoritative RANEPA code registry/grammar is supplied. Step 2 validates
syntax, not actual existence, enrollment or membership. Proposed conservative,
deterministic policy for approval; future format changes need canonical-key
collision review, not a silent normalization change.

1. Require a strict string with raw length 1..128 Unicode code points.
2. NFC normalization (no NFKC, no transliteration). Reject Unicode controls
   including newline/tab, zero-width/bidi format chars, non-allowed scripts,
   emoji and non-ASCII digits. Only ASCII Latin letters, Russian Cyrillic
   letters including Ё/ё, ASCII digits, Unicode Zs spaces and ASCII ".", "-", "/"
   may remain after NFC. Validate before uppercasing; no expansion from
   arbitrary Unicode case mappings.
3. Map Zs to ASCII space, trim outer spaces, collapse runs to one ASCII space.
   Uppercase allowed letters. Do not remove internal spaces, leading zeroes,
   punctuation, or conflate Cyrillic and Latin lookalikes. Mixed alphabet codes
   are distinct if permitted by syntax. No fuzzy matching or automatic alias.
4. Canonical string 1..64 code points; runs of letters/digits separated by
   at most one permitted separator (space, dot, hyphen, slash); no edge or
   consecutive separators. No assumption that codes must contain digits.
   Unicode punctuation variants and fullwidth forms are rejected, not silently mapped.

Examples (fictitious, not verified university groups):
- "  demo-01.2  " -> "DEMO-01.2"
- "аб\u00a0 99.7" -> "АБ 99.7"
- "DEMO01" vs "DEMO 01" and "DEMO-01" vs "DEMO-1": distinct keys.
- Latin "A01" vs Cyrillic "А01": distinct keys.
- "DEMO\n01", "DEMO--01", "/DEMO", "DEMO\u200b01", empty -> 422.
All code inputs parameterized; no interpolated SQL/YQL or raw request logging.

## 4. Proposed storage

### PostgreSQL: shared product catalog

Use the existing SQLAlchemy Base and Database.transaction, no new PG client,
Supabase Auth, Data API, service-role key, or separate connection pool.
Proposed private schema studgroup_product (not exposed via Supabase Data API,
Agent 00 to approve namespace and grants). For an eventual exposed schema,
explicit revoke from PUBLIC/anon/authenticated and RLS deny by default until
reviewed policies; do not grant any browser access. Use least privilege for
backend runtime and separate schema migration owner. Local PG does not assume
Supabase-specific roles exist; test roles/grants in an isolated DB.
Alembic metadata schema inclusion filters must be reviewed, not scan unrelated
Supabase-managed schemas. No cloud configuration change in this task.

institutions:
- id VARCHAR(32) PRIMARY KEY; canonical stable slug "ranepa"
- name VARCHAR(160) NOT NULL; display name "РАНХиГС"
- is_enabled BOOLEAN NOT NULL; initial seed true
- seed migration, not API startup; supported institutions are explicit.

academic_groups:
- id UUID PRIMARY KEY, server-generated random UUID, never recycled
- institution_id VARCHAR(32) NOT NULL FK -> institutions.id ON DELETE RESTRICT
- normalized_group_code VARCHAR(64) NOT NULL, deterministic bytewise collation
  (PostgreSQL C; ensure UTF8 database), nonempty, length check
- status VARCHAR(32) NOT NULL default pending_chat_connection; constrained
  to documented lifecycle pending_chat_connection, active, connection_lost,
  archived (only pending_chat_connection may be inserted by this module).
- created_at TIMESTAMPTZ NOT NULL server timestamp.
- named UNIQUE(institution_id, normalized_group_code) is mandatory, not
  application-only uniqueness. Group lookup uses this index.
- institution_id and canonical code immutable; no group delete/rekey in this
  task. Group status is owned by subsequent group/chat lifecycle; create-or-get
  never resets or modifies an existing status. No creator, student count,
  personal UUID, session ID, membership, Telegram identifier or raw input.
- pending/active/connection_lost can be selected without granting access;
  archived is unavailable for new selections. Archive and group merge/change
  are not implemented here. Cross-DB deletion/archival lifecycle requires a
  separate policy before enabled, including existing selections.

### YDB: user's selected group and progress

Add proposed row table registration_academic_groups in a new versioned schema:
- user_id Utf8 NOT NULL PRIMARY KEY, canonical existing user UUID.
- academic_group_id Utf8, canonical PostgreSQL group UUID.
- institution_id Utf8, canonical slug.
- normalized_group_code Utf8, canonical natural key component.
- selected_at Timestamp UTC.

Non-key columns validated nonnull by adapter, consistent with current YDB
row-table conventions. Strict canonical UUID, code and timestamp checks on
read/write; verify user ownership and linkage with registration_sessions.
The immutable key tuple is a user's selected reference, not a second shared
catalog or source of existence/status; storing it allows resume and semantic
retry without querying PG for an already committed selection. Never store
institution names, group lifecycle, chat info or members in YDB as catalog
duplicates. No cross-database foreign key available. Group reference is only
persisted after confirmed PG commit, keys immutable and no delete/reuse in
this scope. No authorizing access based on this reference.

One selection row per user (not per auth session), insert-only, not UPSERT.
Use same YDB transaction to INSERT selection and update registration_sessions
next_step and updated_at. No second registration_sessions table; existing
progress remains the sole step authority. Invariant:
- display_name: no saved name, no selection.
- academic_group: valid saved name, no selection.
- university_account or later approved steps: valid saved name, exactly one
  validated selection. No skipping intermediate step.
Corrupt/missing/inconsistent rows fail closed with safe error; no implicit
repair, reset, invented group or auto-confirmation. No personal data in PG.
Any future verified membership/role model is outside this PR.

## 5. Cross-DB coordination and transaction algorithm

No distributed transaction between PG and YDB, no XA/2PC, no claim of
all-or-nothing across databases. Make shared group creation independently
idempotent and personal selection atomic. No external side effects inside
retryable YDB callbacks. No nested PG transaction inside YDB transaction.

A. Validate request envelope (existing gate, origin, strict DTO), normalize
   code as pure computation. Inside existing YDB serializable transaction:
   require current session/context using existing service, read user/progress
   and selection. Check step; if identical selection already saved, return
   current state immediately (no PG mutation, no new timestamp, no change of
   later step); different choice -> 409. A new choice requires valid name and
   academic_group state. Commit/close transaction before PG. No PG call for
   invalid context/unauthorized, missing name, conflicting selection.
   Domain validation must not leak other user's state; respect existing
   protocol-vs-auth error ordering. Normalized unknown institution is only
   looked up after session validation.

B. PostgreSQL transaction at READ COMMITTED:
   validate enabled institution (current seed; lock shared institution row
   during create-or-get if necessary to serialize administrative disable;
   no such admin operation in scope). For known natural key:
     INSERT INTO academic_groups (...) VALUES (...)
       ON CONFLICT (institution_id, normalized_group_code) DO NOTHING
       RETURNING id, institution_id, normalized_group_code, status;
   If no returned row, issue a separate SELECT by unique natural key in same
   READ COMMITTED transaction (new statement snapshot sees winner). Do not
   combine loser lookup with INSERT in a single CTE snapshot. Do not use
   unconditional no-op UPDATE to force RETURNING or overwrite existing status.
   Check allowed status, validate actual row and exact key. No user identity
   passed to PG repository. Return group reference only after confirmed COMMIT
   of this transaction. Unique constraint, not pre-read alone, is arbiter.
   UUID collision on unrelated primary key: fail safely, bounded reattempt
   with new candidate only on positively classified conflict; never change
   a previously committed ID.

C. In new existing YDB serializable read/write transaction:
   re-run require_session with original cookie/context and time, re-read
   progress/selection. If same choice now saved, return current state;
   if different, 409. If still eligible, ensure immutable PG-confirmed key
   matches requested key; insert personal row and update progress atomically.
   Validate resulting state. Return 200 only after YDB confirmed commit.
   No Set-Cookie or session extension. Any confirmed YDB conflict is retried
   only via the single existing bounded runner; each attempt rechecks session,
   selection and step. PG phase must never rerun from inside that callback.

No compensation delete of shared groups; a group with no personal selection
is a valid pending shared record and has no access grant. Another request may
have selected it already, and PG cannot reliably know which YDB users reference
it. Automatic cleanup/garbage collection is excluded; owner to approve future
lifecycle and quotas before any live registration. No user identifier in PG
outbox/lock/audit record; no cross-DB saga job required for the synthetic slice.

### Failures, retries, concurrency

- PG rejected/unavailable before confirmed commit: 503, no new YDB selection.
  PG commit acknowledgement lost: 503, do not advance YDB or claim rollback.
  Retry same normalized key resolves whichever shared row actually committed.
- PG committed but API stops before YDB or YDB unavailable: 503 or lost
  connection. The group may exist without selection. User remains on step 2
  if YDB has no selection; retry same key finds same group and saves once.
- YDB confirmed abort: existing runner retries entire YDB-only callback,
  not PG. Budget exhaustion -> 503. On unknown YDB commit (timeout/transport/
  UNDETERMINED), return 503 without falsely claiming rollback or retrying
  mutation blindly. GET state with original active context or a fresh
  authenticated launch tells actual persisted progress; retry same PUT is
  safe. No new cookie on any failure.
- Response lost after both commits: GET state returns saved selection and
  next step; repeated same PUT returns identical persisted choice without
  timestamps or progress change. No explicit idempotency key is necessary;
  canonical group key plus one selection per user is the semantic key.
- Many users choose same key concurrently: unique PG index yields one UUID;
  all eligible users save separate YDB selections to that same UUID. None
  is privileged. Same user + same key in multiple valid contexts: one
  selection; losers re-read and return same reference. Different keys from
  same user: first committed YDB choice wins; losing request 409; either
  shared group might already have been created, both remain pending if new.
- Logout/expiry/account change between phases: recheck original context and
  auth on phase C; no personal mutation when revoke/expiry wins, shared
  group may remain. Already-admitted original-context requests follow
  existing session ordering; no frontend reuse of late old-context responses.
  No mutation to another user's progress.
- GET directory reads YDB auth then PG catalog; no personal data in directory.
  A request already admitted under valid session has the same existing
  in-flight session semantics. GET state for confirmed selection needs only
  YDB; global /readyz still requires both DBs.
- Bounded existing PG pool/connect/statement/lock timeouts (lock_timeout <=
  statement_timeout); no unbounded retry on statement/commit errors. YDB
  each phase uses the existing 3 attempts/3s budget, no SDK retry helpers
  nested, no outer repeated whole saga. Propose total monotonic request
  budget 8s with remaining-time caps per phase; exact feasibility and
  readiness latency measured in implementation; if remaining budget cannot
  safely be propagated without shared runner changes, escalate Agent 00.
  Never promise a hard network deadline from a Python timeout alone.

## 6. Versioned migration and rollout (no migration executed here)

PG proposed next Alembic revision 0002_academic_groups with down_revision
0001_foundation; allocate actual revision/name with Agent 00 to avoid
parallel migration conflict. Historical unmerged identity migration 0002
is absent; do not resurrect its personal tables. Create private namespace,
two catalog tables, constraints and seed RANEPA in one migration. Explicit
schema-scoped metadata import/config, grants review. Idempotent application
through Alembic, not manual DDL or startup. On local disposable DB only:
upgrade, Alembic check, downgrade, upgrade; verify data/constraints and
no personal tables. Do not DROP nonempty permanent catalog or referenced
groups; production downgrade requires coordinated backup/ref disposition
and explicit approval. No backfill or legacy connection.

YDB proposed additive v0002_registration_academic_groups, number to be
reserved by Agent 00 (other registration agents may need schema changes).
Keep immutable v0001 DDL and checksum. Current runner only accepts one
ledger record and knows exactly v0001 tables; cannot just add a file:
Agent 00 must allocate ownership of shared migration-runner/version policy.
Proposed generalization: ordered manifest of immutable version files with
per-version checksum, exact expected cumulative metadata; recognize and
validate existing v1 ledger, apply additive DDL idempotently, verify
expected v1+v2 schema, then record v2 only after full verification.
Validate exact PK/types/nullability/indexes/TTL; reject unknown versions,
checksum drift or missing version/table. Handle empty fresh install (v1
then v2), existing v1 (no personal backfill: all existing step1/step2
records have no selection), partial DDL (resume if exact metadata matches),
and concurrent migration prohibition. No auto DDL at API startup, no
destructive downgrade, no rewriting applied v1 history. Old binary expects
single ledger v1 and must fail closed after upgrade; coordinated rollout
and rollback to compatible YDB-aware build, gate closed until healthy.
Agents 04/05 must not independently rewrite runner or common enums.

After architecture approval: own modules proposed
domain/academic_group.py, application/academic_group.py,
storage/academic_group_models.py and storage/academic_group.py (shared
catalog only), API handler in dedicated module using common registration
router helpers. YDB selection operations use the existing YdbRepository
and RegistrationStore port, no second adapter/connection/session logic.
Exact shared touch list must be assigned by Agent 00: domain/registration.py,
domain/registration_store.py, application/registration.py, API DTO/router,
REGISTRATION_PATHS/middleware allowlist, YDB repository/schema runner and
migration, Alembic env/metadata, canonical OpenAPI/export + generated FE
types (frontend owner). Do not start implementation on these until accepted.
Agent 00 to coordinate PRs on fixed base, merge order and integration CI.
No other agent branches or frontend edits by Agent 04.

## 7. Acceptance tests after approval

Run only on synthetic isolated PG and real local YDB using existing harness,
actual mounted gateway; keep existing 102 backend tests and all three CI
checks on integration. No skipped required integrations. Candidate new cases:
- Seed exactly RANEPA, directory protected, disabled/unknown institution,
  invalid/oversized/nonstring/extra-field input, normalization boundaries,
  Cyrillic/Latin confusables not coalesced, canonical code uniqueness
  scoped by institution (synthetic second disabled/test institution in
  fixture, not launch support).
- Real PG concurrent first insert and conflict loser SELECT (separate
  sessions), N distinct users, no duplicate UUID or membership/owner.
  Existing group reuse without status/timestamp mutation; archived reject.
- YDB concurrent same and different selection for same user across two
  contexts/pools, exactly one row and monotonic step; replay same key after
  advanced step, conflict other key; stale name-save must not regress step.
- Cross-store fault injection: failure before PG commit, lost PG ack before
  and after commit, PG commit then YDB failure, abort at partial selection
  insert, lost YDB ack before and after real commit, API restart/resume,
  lost response, retry canonical-equivalent key. Verify both DB contents
  and no orphan personal link; do not delete legitimate pending shared row.
- Missing/revoked/expired session, context mismatch including duplicates,
  stale tab and account switch, revoke/expiry race between phases, fresh
  auth restores own group, no cookie issuance, no personal/group data access
  before verified membership, no role escalation, no raw code/IDs/proof/
  cookie/SQL parameters in logs. ASGI /api and nested mount, no-store on
  all statuses, slash aliases return 404 without Location.
- No PG personal rows; no calls to PG for invalid/unauthorized initial
  requests; no lookup of other user's selection; no second auth/store.
- Schema exact metadata and checksums, v1->v2 and fresh migration, repeated
  migration, incompatible/partial schema, readiness recovery and both DB
  outage matrix. Alembic roundtrip and lock/deadline limits. Canonical
  OpenAPI generated check only after shared contract approval.
- Frontend owner tests restore/next-step/error states using agreed DTO,
  synthetic HTTPS test harness and no browser trust of code as permission.

## 8. Required decisions from Agent 00

1. Confirm API routes, institution slug/DTO, new error codes, shared state
   field and exact next-step enum (coordinate Agent 05/LK and FE).
2. Confirm normalization grammar and limits; no official enrollment-format
   verification claimed. Confirm first committed selection wins; no change
   without separate approved flow. Confirm archived handling/lifecycle.
3. Confirm private PG schema, two catalog tables, status set, seed and
   revision allocation. Confirm YDB reference table and immutable key tuple,
   schema version, shared runner ownership and forward-step invariant.
4. Confirm two-phase idempotent protocol, tolerated unreferenced pending
   catalog row, unknown commit behavior, proposed time budget and no
   compensation deletes. Approve minimal shared code touch list and review
   ownership, migration order and integration CI trigger policy.
5. Approve implementation only after above. No LK, bot or completion work.

References: PostgreSQL 16 transaction isolation and INSERT docs
(https://www.postgresql.org/docs/16/transaction-iso.html,
https://www.postgresql.org/docs/16/sql-insert.html);
YDB native transaction docs (https://ydb.tech/docs/en/concepts/transactions);
Supabase Data API security (https://supabase.com/docs/guides/api/securing-your-api).
These are technical design references, not verification of deployed settings.

Current status: architecture review only. Existing fixed-base CI was green
before this proposal. No new code or schema tests executed, no changes to
the active OpenAPI, no production or cloud resources accessed/created.
