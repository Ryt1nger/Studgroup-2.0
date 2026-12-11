# SG-BE-002 — Registration: Identity & Profile
## API contract proposal (awaiting architecture approval)

Status: **DRAFT — not implemented, not approved**. Base main: `b22765d38438438e0b1c611055a9cea3b6c5badf`.
This is the first review checkpoint requested in SG-BE-002. The machine-readable
proposal is [registration-identity.openapi.json](../packages/contracts/proposals/registration-identity.openapi.json).
It describes only the proposed new operations. The active generated
`packages/contracts/openapi.json` is unchanged and remains the source of truth
for implemented endpoints. Do not generate frontend production clients from this proposal.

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

All new routes are JSON (except the cookie headers), HTTPS same-origin, and use
the existing error envelope and server-generated X-Request-ID. No credentials in
URLs or JSON responses. All responses on these routes, including errors, have
Cache-Control: no-store. No permissive CORS. Unsafe methods require an exact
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
username, chat, bot, proof digest or secret. Expiry is an RFC 3339 UTC timestamp.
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
| 413 | request_too_large | Body exceeds cap |
| 415 | unsupported_media_type | Body is not JSON |
| 422 | validation_error | Malformed DTO / invalid name, same safe Foundation envelope |
| 503 | registration_disabled | Test registration unavailable (default) |
| 503 | dependency_unavailable | Database unavailable; retry when ready |
| 500 | internal_error | Unexpected error; show safe message and request ID |

Existing 404/405 behavior remains unchanged. DELETE is idempotent: unknown,
missing, expired or revoked cookie does not disclose account existence; clear
cookie and return 200. Database failure during revocation is 503 (not a fake
success); client may retry. The new cookie is emitted only after commit.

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
  Enforce uniqueness in PostgreSQL, not an in-memory cache; keep consumed
  proof digest until the proof is no longer acceptable, even if session revoked.
  Verify signature, age, consent and origin on every exchange, including retries.
- A repeat with the same already-active, matching session cookie may return its
  current state (200, same session, no new token, no expiry extension). This is
  an authenticated read, not a second authentication using initData.
  All other reuse returns 409 and no user data or new cookie. A response lost
  before the browser receives its cookie requires a fresh Telegram launch proof.
- New proof for the same Telegram ID finds the existing internal UUID and
  registration progress. Different valid proof may establish a new session;
  revoke the old incoming cookie session in the same transaction, including
  account switches; do not revoke unrelated devices' sessions.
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
Session validation, ownership and permission are enforced server-side;
expired/revoked/unknown tokens never authorize a request. Serialize mutations
against the session row so revocation and write cannot race past one another.

A new Mini App launch must exchange its own fresh signed initData before
displaying any saved profile; never show previous-account state on a failed
exchange. For a known ongoing launch, authenticated GET supports reload/resume;
a new proof restores progress even after session expiry. If a browser loses
its cookie or the launch proof is stale, reopen Mini App for a fresh proof.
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
No schema changes in this draft PR checkpoint.

## 6. Implementation / acceptance plan after approval

No new dependency is expected (stdlib hmac/hashlib/secrets/unicodedata,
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

## 7. Decisions to approve before coding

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

This checkpoint is documentation only. Do not merge as a finished feature.
Implementation, migration, active OpenAPI update and feature tests follow
explicit architecture approval of this proposal.
