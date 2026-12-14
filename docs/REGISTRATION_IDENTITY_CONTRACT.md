# SG-BE-002 — Registration: Identity & Profile
## API contract proposal (awaiting architecture approval)

Status: **ARCHITECTURE APPROVED with mandatory context isolation (SG-BE-002 review)**. Implemented in this PR; active generated OpenAPI is authoritative. Base main: `b22765d38438438e0b1c611055a9cea3b6c5badf`.
This records the accepted contract and the mandatory review clarifications. The machine-readable
proposal is [registration-identity.openapi.json](../packages/contracts/proposals/registration-identity.openapi.json).
It describes the new operations; the generated active OpenAPI remains the source of truth for implemented endpoints. Coordinate frontend generation against the implementation SHA.

## 1. Scope and legal gate

Only Telegram identity, display name, resumable progress and limited authentication
sessions. No group selection/membership, bot installation, LK, SDO, schedules, AI,
real Telegram calls, real personal data or production access. Full registration
and product authorization cannot be granted by this slice.

Proposed implementation must fail closed: disabled by default, activation only
in an isolated **test** environment with an explicit test-only switch, an injected
synthetic signing key (not a real bot token), and an allowlisted test origin.
Tests construct signed synthetic initData in memory. Staging/production and ordinary
local startup remain disabled; no real token provision or live Telegram app launch.
Disabled registration routes return 503 registration_disabled before parsing
identity request bodies. Existing health/readiness remains independent.

Before sending any initData or profile data, the test client must present a
clearly labelled synthetic consent and get a separate affirmative action.
The server requires the explicit accepted test consent version before validating
identity or creating records; the test consent marker, version and timestamp
are committed with the initial state, and re-affirmed on a new authentication
if required by the version. An absent field is a malformed DTO (422); false or
unsupported version is 403. No real legal consent is inferred from this marker,
Mini App launch or signature. Real consent text, legal basis, retention, withdrawal,
storage and deployment require separate approval before any live processing.
No consent ledger for real users or real legal workflow in this task.

## 2. Proposed HTTP interface

All new routes are JSON (except the cookie headers), HTTPS same-origin (exact configured test origin), and use
the existing error envelope and server-generated X-Request-ID. No credentials in
URLs or JSON responses. All responses on these routes, including errors, have
Cache-Control: no-store. No permissive CORS. Query strings are rejected (422), registration trailing-slash aliases return 404 rather than redirecting. Protocol, DTO and origin validation can reject a malformed request before the transactional session-context check. Unsafe methods require an exact
allowlisted Origin (missing, null or mismatch -> 403); JSON body routes require
application/json (415 otherwise). Limit authentication/profile request bodies
to 32 KiB before full buffering, including chunked requests; reject 413 if exceeded.
Proposed routes:

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| POST | /auth/telegram | Verify a Telegram launch and establish limited session | 200 RegistrationState + Set-Cookie on new session |
| GET | /registration/state | Read own persisted registration progress | 200 RegistrationState |
| PUT | /registration/profile | Save/replace own display name | 200 RegistrationState |
| DELETE | /auth/session | Revoke current session and clear cookie | 200 {"status":"ok"} |

### DTOs

POST body (example uses a placeholder, not a credential):

```json
{
  "init_data": "<synthetic signed Telegram query string>",
  "test_consent": {"version": "identity-profile-test-v1", "accepted": true}
}
```

`init_data` is a strict string, 1..16384 characters, original query string
from the Telegram adapter; neither initDataUnsafe nor a frontend-supplied
user_id/telegram_user_id is accepted. Reject unknown request properties and
non-strict types. Consent version is a nonempty string up to 64 characters;
accepted is a strict boolean. The version above is the only supported
synthetic consent marker in this slice.

All three state-returning operations use the same RegistrationState DTO:

```json
{
  "user_id": "00000000-0000-4000-8000-000000000001",
  "registration_session_id": "00000000-0000-4000-8000-000000000003",
  "display_name": null,
  "next_step": "display_name",
  "registration_complete": false,
  "access_scope": "registration",
  "session_expires_at": "2026-12-12T12:00:00Z"
}
```

After saving the name, display_name contains normalized text and next_step
becomes academic_group; registration_complete stays false. The academic_group
value indicates the next future step, not an implemented endpoint.
user_id is the internal UUID, not Telegram ID. Do not return Telegram profile,
username, chat, bot, proof digest or secret. Expiry is an RFC 3339 UTC timestamp. registration_session_id is the public auth_sessions.id, not the registration progress PK and not a credential.
No input user_id on state/profile/logout; ownership comes only from the session.

PUT body:

```json
{"display_name":"  Саша   Иванов  "}
```

Input strict string, 1..256 Unicode code points before normalization. Normalize
NFC, trim and collapse Unicode space separators (Zs) into single ASCII spaces.
Reject line/paragraph separators, control characters, private-use/unassigned
characters, lone surrogates, bidi/other format controls (except ZWNJ/ZWJ used
in legitimate scripts or emoji; reject standalone joiners). Result 1..80 code
points and at least one visible letter, number or symbol. No passport-name
requirements; allow non-Latin scripts, combining marks, punctuation and emoji.
Use bound SQL parameters and JSON serialization; client renders plain text,
never raw HTML. Do not log either input or output name. Invalid name -> 422.
The input schema length is the pre-normalization bound; output max 80.
PUT is idempotent for the same normalized name; changing it before later
registration is allowed. Concurrent distinct writes serialize; last committed
write wins. Name save and step update are one transaction. Repeating GET never
mutates progress or extends session expiry.

### Errors

Existing format (do not change Foundation DTO):

```json
{"error":{"code":"session_invalid","message":"Session is invalid or expired","request_id":"00000000-0000-4000-8000-000000000002"}}
```

Stable codes; fixed messages, not exception text. X-Request-ID equals error.request_id.
New status/code mapping (same meanings in all operations):

| HTTP | code | When / client behavior |
| --- | --- | --- |
| 401 | telegram_init_data_invalid | Malformed signed payload, invalid hash, missing/invalid signed user ID; reopen Telegram |
| 401 | telegram_init_data_expired | Correctly signed auth_date outside time window; reopen Telegram |
| 401 | session_invalid | Missing, malformed, expired or revoked cookie on state/profile; reauthenticate |
| 403 | test_consent_required | Explicit test consent rejected or unsupported; do not send data again before acceptance |
| 403 | origin_not_allowed | Unsafe request not from approved origin; no mutation |
| 409 | telegram_init_data_replayed | Proof already consumed without matching active session; reopen Telegram, no silent fallback to another account |
| 409 | session_context_mismatch | Missing, malformed, duplicate or different X-Registration-Session-ID with a known cookie; clear only this tab's in-memory state and reopen Mini App; no cookie change, data or mutation |
| 413 | request_too_large | Body exceeds cap |
| 415 | unsupported_media_type | Body is not JSON |
| 422 | validation_error | Malformed DTO / invalid name, same safe Foundation envelope |
| 503 | registration_disabled | Test registration unavailable (default) |
| 503 | dependency_unavailable | Database unavailable; retry when ready |
| 500 | internal_error | Unexpected error; show safe message and request ID |

Existing 404/405 behavior remains unchanged. DELETE is idempotent: a missing/unknown cookie returns 200 without Set-Cookie; a known cookie requires its matching context even if expired/revoked, and then revokes/clears it with 200. No clearing of an unknown or mismatched context. Database failure during revocation is 503 (not a fake success); client may retry. Cookie issuance/clearing follows commit. A simultaneous browser cookie replacement can still cause loss of a session due to response ordering; the context check prevents account mixing, and the client must reopen rather than fall back.

## 3. Telegram verification and replay policy

Official specification:
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
(backend HMAC method, not the separate third-party Ed25519 method).

- Parse URL-encoded key/value pairs exactly once as UTF-8. Reject malformed
  escapes, duplicate keys, invalid field names/values that make canonical
  serialization ambiguous (including raw CR/LF), invalid hash encoding,
  invalid JSON/duplicate JSON keys in signed user, missing auth_date/user/hash.
  Do not deserialize/re-serialize user before signature verification.
- Compute data-check-string from decoded fields except hash, sorted by key,
  joined by LF as key=value. Include signature and any other signed field if
  present; do not use an allowlist that silently drops signed fields.
- Derive key HMAC-SHA256(key=b"WebAppData", message=server signing secret),
  then HMAC-SHA256(key=derived key, message=UTF-8 data-check-string).
  Compare received 32-byte hash in constant time. No client-side trust,
  no unsigned fallback, no Telegram network request.
- Only after integrity verification check auth_date (UTC server clock,
  maximum age 300 seconds; allow at most 30 seconds in the future;
  reject older/further-future values). Parse signed user.id as a strict
  positive integer, <= 2^52-1 (no bool, decimal string, float, username).
  Store as BIGINT. Ignore unneeded signed personal attributes; never persist raw proof.
- Use SHA-256 of verified signature/hash bytes (normalized, not raw query string)
  as proof_digest; key-scoped in the single synthetic signer context.
  This makes reorderings, equivalent percent encodings, hex-case changes
  and alternate wire representations share the same replay identity.
- One verified proof may create at most one session across all processes.
  Enforce uniqueness in PostgreSQL, not an in-memory cache; retain consumed proof digest even after revocation/expiry. No purge is implemented in this slice. Any later cleanup must retain it at least through proof_valid_until (inclusive) and account for in-flight transactions.
  Verify signature, age, consent and origin on every exchange, including retries.
- A repeat with the same already-active, matching session cookie and independently verified current proof may return its current state (200, same session, no new token, no expiry extension). If a context header is supplied it must match the cookie's known session; otherwise 409. This is
  an authenticated read, not a second authentication using initData.
  All other reuse returns 409 and no user data or new cookie. A response lost
  before the browser receives its cookie requires a fresh Telegram launch proof.
- New proof for the same Telegram ID finds the existing internal UUID and
  registration progress. Different valid proof may establish a new session. If the caller explicitly supplies the old matching session context, revoke that incoming session in the same transaction, including account switches. A fresh launch with no context may replace the shared browser cookie only after fresh valid proof; do not revoke another tab's session without its matching context. Unrelated sessions expire normally. Explicit mismatched context never revokes or replaces a cookie.
  Do not silently use an existing unrelated cookie when a new proof fails.

## 4. Session design and frontend boundary

Proposed opaque server-side registration session: cryptographically random
32 bytes (base64url, unpadded), never stored as raw value. Persist SHA-256 token
digest (unique), server-side scope, expiry and revocation. No JWT, refresh
endpoint or external session dependency. High entropy makes a digest suitable
for lookup without keeping a reusable secret. Absolute lifetime 24 hours;
no sliding renewal. Cookie `__Host-sg_registration`: Secure, HttpOnly,
SameSite=Lax, Path=/, no Domain, Max-Age=86400, never in URLs or localStorage.
Use an HTTPS test transport and an allowlisted origin; no insecure cookie
fallback. DELETE clears it with identical attributes and Max-Age=0.
Session validation, ownership and permission are enforced server-side; expired/revoked/unknown tokens never authorize a request. GET state, PUT profile and DELETE session require X-Registration-Session-ID with a known cookie. This public UUID is returned by successful auth; it is not sufficient for authorization. Compare cookie-derived session ID before returning data or mutating anything. A missing, malformed, duplicate or mismatched context with a known cookie returns 409 session_context_mismatch, with no Set-Cookie or state mutation. With no valid/known cookie, state/profile return 401; logout is idempotent as above. POST auth always verifies proof and consent; an optional header identifies the prior tab context (a supplied header must match a known cookie; without a known cookie return 409 if supplied). Serialize mutations
against the session row so revocation and write cannot race past one another.

A new Mini App instance must exchange its own fresh signed initData before displaying any saved profile; cookie-only bootstrap is forbidden. Keep the returned context ID in instance memory, never shared localStorage, never infer it from the cookie or a different tab, and send it on each subsequent protected request. For a known running instance, GET with the matching context supports resume. A reload that loses instance memory is a new bootstrap: exchange fresh proof, or reopen Mini App if stale, replayed or cookie lost. On 409 mismatch/401 invalid session, discard only local instance state and prompt reopen; do not issue logout for the other tab or automatically retry with its context. New valid proof for a different account restores only that account's state. Concurrent requests already admitted under the old cookie can complete for that old context; frontend must ignore late responses after its instance changes context. Never show previous-account state on a failed exchange.
Existing frontend foundation uses credentials: same-origin. A same-origin
API proxy/hosting arrangement is assumed by this proposal. Embedded Telegram
Web clients may block third-party cookies; real WebView/browser compatibility,
CSRF/origin handling and deployment topology must be approved and tested
before live use. No weakening SameSite, no localStorage bearer fallback in
this slice. If architecture prefers an alternative transport, revise this
proposal before implementation. Frontend code is not changed here.

## 5. Minimal relational model (proposal)

All timestamps UTC TIMESTAMPTZ; no external ID used as public user identifier.

| Table | Columns and constraints |
| --- | --- |
| users | id UUID PK, display_name nullable VARCHAR(80), created_at, updated_at |
| telegram_accounts | telegram_user_id BIGINT PK (positive, <= 2^52-1), user_id UUID UNIQUE NOT NULL FK users, created_at |
| registration_sessions | user_id UUID PK/FK users, next_step enum/check (display_name, academic_group), test_consent_version NOT NULL, test_consent_at NOT NULL, created_at, updated_at |
| auth_sessions | id UUID PK, user_id UUID NOT NULL FK users (index), token_digest BYTEA UNIQUE NOT NULL (32 bytes), proof_digest BYTEA UNIQUE NOT NULL (32 bytes), proof_valid_until, scope CHECK registration, created_at, expires_at, revoked_at nullable |

Initial name null and state display_name; a nonempty valid name and state
academic_group are written atomically. No duplicated completion flag in DB:
API registration_complete is always false and access_scope registration in
this slice. No profile import from Telegram or product tables. Test consent
is a synthetic marker tied to the registration, not legal evidence. No
cascade deletion or production retention policy assumed; deletion/withdrawal
and real consent storage are deferred to legal review.

Transactional create-or-get by Telegram ID: use a PostgreSQL transaction-level
lock keyed by identity (or equivalent unique insert/savepoint retry) plus
DB unique constraints. Create user, account, registration and auth session
in one transaction; failed proof, conflict or rollback leaves no orphan.
Unique proof constraint is the final replay guard; never issue a cookie before
commit. Concurrent same-proof calls without matching cookie: exactly one
creates a session, others 409. Concurrent distinct valid proofs for the same
Telegram ID: one user/account/registration, separate sessions. All reads and
writes bind to authenticated user UUID; no mass assignment.

New Alembic revision after 0001_foundation; leave original unchanged. Upgrade
creates only the four tables/constraints/indexes; downgrade drops only new
tables in FK-safe order on disposable test DB. Downgrade destroys new data;
no live execution or destructive production operation authorized. Import
model metadata into Alembic; verify upgrade/check/downgrade/upgrade in CI.
Implemented in revision 0002_registration_identity; the previous Foundation migration is unchanged.

## 6. Implementation / acceptance checks

No new dependency is required (stdlib hmac/hashlib/secrets/unicodedata,
existing FastAPI/Pydantic/SQLAlchemy/PostgreSQL). Keep Telegram verification
in adapter, session/registration policy in application/domain, persistence
in storage and HTTP DTO/error mapping in API. Reuse safe logging, request ID
and transactions from Foundation. Log only stable error categories, request
ID, static route template/status/duration; never user IDs, cookies, initData,
consent content, names, headers, raw URLs, SQL parameters or exception text.
Ensure startup configuration errors cannot leak secrets.

Required tests (synthetic only):
- Known independently constructed HMAC vector, optional signed signature field,
  positive/negative 52-bit IDs, unknown/missing/duplicate/malformed fields,
  reordering/encoding equivalence, tampering and stale/future auth_date boundaries.
- Gate disabled, no consent, wrong version/origin/content-type/oversize; no
  persistence on rejection; no real network calls.
- First login, repeat fresh login, same proof with/without matching cookie,
  lost-response behavior, parallel same/distinct proof requests, rollback and
  row counts in real isolated PostgreSQL.
- Name normalization across scripts and Unicode whitespace, valid punctuation/
  emoji, empty/long/control/format-invalid names; PUT idempotence; restore across
  launches; registration_complete false; owner isolation and account switch.
- Cookie flags, no-store, exact Origin, absolute expiry, revocation, logout
  idempotence, concurrent revocation/mutation, missing/invalid session.
- Sentinel secrets/private fields absent from API/driver/server logs and error
  responses; no raw proof or raw token in database.
- New migrations, no schema drift, generated OpenAPI equality, Foundation
  regressions, Ruff, mypy, Pytest, PostgreSQL, Docker, clean checkout and full CI.

The existing frontend CI runs contracts:check against the generated
apps/web/src/shared/api/generated.ts and the active packages/contracts/openapi.json.
Updating active OpenAPI after approval requires coordinated regeneration by
the frontend owner; backend must not edit frontend files or disable that CI.
Plan the integration/PR order with the architecture and frontend chats.
Do not declare full CI green until relevant checks actually pass.

## 7. Approved decisions and integration gates

1. Routes, DTOs and limited registration-only scope, including logout.
2. Same-origin HttpOnly cookie, 24-hour absolute session, 5-minute proof age,
   30-second future tolerance, same-session retry without issuing new credentials,
   other replay 409, account switch/reopen behavior.
3. Name normalization and two persisted steps; no group module.
4. Four-table model and transactional/replay constraints.
5. Explicit synthetic consent before identity processing and test-only fail-closed
   gate; no real processing until legal approval.
6. Frontend contract regeneration coordination and live cookie compatibility
   validation as separate gates.

Architecture review approved the contract with the session-context amendments above. The implementation, migration, generated OpenAPI and feature tests are committed; frontend regeneration remains coordinated.

## 8. Running the isolated tests

From repository root, using the existing locked dev environment and disposable
PostgreSQL database, apply `alembic -c apps/api/alembic.ini upgrade head`, then
run `pytest -q apps/api/tests`. The tests inject a synthetic signer in memory;
no real Telegram token or external service is needed. Normal API startup leaves
registration disabled. For a controlled test harness only, use explicit
`SG_ENVIRONMENT=test`, `SG_REGISTRATION_TEST_ENABLED=true`,
`SG_REGISTRATION_TEST_SIGNING_KEY` matching synthetic- followed by 32–128 URL-safe
characters, and `SG_REGISTRATION_TEST_ORIGIN` (defaults to https://testserver;
HTTPS .test hostnames with optional port also allowed). Do not use any actual
Telegram identity or token. Plain HTTP does not authorize requests. Production,
staging, or local cannot enable the registration gate. Test consent and origin
must be explicit on each exchange. Test credentials and synthetic identities
must never be used for live data. The test gate is not proof of legal consent.

The active OpenAPI contains RegistrationStateResponse and RegistrationStep
schema names; fields are as approved. No frontend files are modified in this PR.
Proof rows are intentionally retained (including revoked/expired sessions); a
later retention policy requires separate approval before processing real data.

## 9. SG-BE-002.1 — delivery gateway and HTTPS integration

The same public origin serves the web application and /api/*; canonical
OpenAPI paths remain relative to the API base, not hardcoded to /api.
Starlette Mount preserves the external path in ASGI scope["path"] and
provides the accumulated mount prefix in scope["root_path"]. The middleware
uses the router-relative path with a segment-boundary check, never a header
or a raw URL. For all four registration routes and trailing-slash aliases,
including 4xx/5xx, return Cache-Control: no-store and a server request ID;
aliases return structured 404 without a Location header. Logs contain
only canonical allowlisted route labels; no query, cookie, context ID,
profile, initData or unrecognized raw path.

Regression tests: apps/api/tests/test_registration_mount.py. Both an isolated
Mount/lifespan fixture and the actual infrastructure gateway are exercised.
While PR #7 is independent, backend CI reads its reviewed immutable SHA
6de12d192c5b0161e1cd8308b2033a7a4742af19 into RUNNER_TEMP without merging
or editing its branch. After the gateway file exists in the checkout, CI uses
that file. Only the gateway's static asset directory and API settings are
substituted in tests; the actual Mount and lifespan are unchanged. ASGI HTTPS
transport does not perform TLS negotiation. For local combined regression,
set SG_GATEWAY_SOURCE to the reviewed staging_gateway.py and run pytest with
the disposable DB migrated to head.

### Frontend coordination: proposed browser acceptance harness

Use a disposable combined checkout containing the accepted backend SHA,
frontend registration work and PR #7 gateway, after architecture approval
of the integration order. Do not edit the backend from the frontend PR or
weaken the test gate. Build the actual staging image (frontend types must
already be regenerated), run the actual gateway over TLS, and use one
local-only HTTPS origin: https://studgroup.test:8443. Map studgroup.test to
127.0.0.1 in the isolated runner (hosts entry or Chromium host resolver);
generate a short-lived test certificate with SAN DNS:studgroup.test and
trust it only in the isolated test runner/browser. Do not change global
TLS settings or use an insecure cookie fallback. The existing HTTP Vite
dev/proxy test configuration is not sufficient for this registration flow.

Suggested reproducible setup in the combined checkout (Linux CI; the frontend
owner may implement an equivalent isolated HTTPS runner):
- Start a fresh Compose project using infrastructure/compose.backend.yml,
  service db only; apply Alembic upgrade head against that disposable database.
  Do not point at Supabase or Render.
- Build infrastructure/docker/staging.Dockerfile as a test image. Start its
  staging_gateway:create_gateway with uvicorn --factory --host 0.0.0.0
  --port 8443 --ssl-keyfile /test-tls/key.pem --ssl-certfile /test-tls/cert.pem
  --no-access-log, overriding only the test container entrypoint. Mount the
  generated temporary key/cert read-only with permissions appropriate for the
  container user; bind host port 8443 to 127.0.0.1 only. Join the Compose
  project's default network; use db:5432/studgroup_test in SG_DATABASE_URL.
  Migration command may be executed in a separate disposable container on
  that same network, before the gateway starts.
- Set SG_ENVIRONMENT=test, SG_REGISTRATION_TEST_ENABLED=true,
  SG_REGISTRATION_TEST_ORIGIN=https://studgroup.test:8443 and a freshly
  generated synthetic signing key in SG_REGISTRATION_TEST_SIGNING_KEY
  (synthetic- plus 32–128 URL-safe characters). Pass the same key exclusively
  to the isolated test signer, not to the web bundle, browser or logs.
- Playwright baseURL https://studgroup.test:8443; API base /api/; no cross-origin
  calls, no redirects and no artificial injection of the session cookie.
  Generate signed initData with current auth_date, unique query_id, synthetic
  user ID and HMAC-SHA256 using the test signer; inject only the signed
  proof into the test-only Telegram host fixture. Obtain explicit test consent
  before exchanging proof. Keep context UUID in each instance's memory.
- Assert genuine Set-Cookie flags and browser cookie round trip, POST
  /api/auth/telegram, GET /api/registration/state, PUT /api/registration/profile,
  DELETE /api/auth/session, stale/missing context, cross-tab account switching,
  expired/replayed proof, no-store and no redirect on aliases. Avoid logging
  response bodies, proof or cookies; sanitize screenshots/traces and keep
  all data synthetic. Cleanup the gateway, Compose project/volume and temporary
  TLS material after tests, including failure paths.

The browser harness is a coordination proposal, not a claim that frontend
has implemented or passed it. The backend ASGI gateway tests are independent
of the future browser acceptance. No frontend or live infrastructure changes
are part of SG-BE-002.1.

## 10. SG-BE-002.3 — approved storage replacement

Architecture approval at 7ac561189709bf7b5663256d0b22d44a9a4cdce0 supersedes all PostgreSQL-specific registration storage, migration, locking and test infrastructure descriptions above. The public routes, DTOs, session/consent/security behavior and generated OpenAPI remain unchanged. The four logical entities and digest guards now belong exclusively to YDB; see YDB_USER_STORAGE_PROPOSAL.md and YDB_USER_STORAGE_RUNBOOK.md. Readiness requires PostgreSQL and YDB, and the isolated HTTPS harness must start both, initialize the YDB schema separately, and never enable registration in staging. No old PostgreSQL registration tables, fallback or dual-write. The prior 0002 revision was not applied to persistent environments per owner/infra confirmation and is removed before merge; the remaining Alembic head is 0001_foundation.
