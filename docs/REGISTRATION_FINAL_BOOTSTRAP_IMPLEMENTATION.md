# Agent 04 — initial preparation and final registration
Base 2a6c408f4a63a3e648748b7481c79416e37502dc. Interface checkpoint
2708e41eb99e046fa596d50aa5ae1f3e79e25a82, Draft PR #21.
No old queue/scheduler/source code, no external call, no actual source formats.

## Durable queue
- PG revision 0004_registration_bootstrap: public_bootstrap_jobs, one group UUID
  primary key. Atomic insert-on-conflict with group catalog create-or-get. Migration
  seeds a missing initial job for pre-existing nonarchived groups; a successful
  receipt is reused, not repeated for another student. No invented freshness TTL:
  approved source and refresh policy must be defined before real operation.
- YDB v0005_registration_bootstrap: personal_bootstrap_jobs and
  registration_completions. Current personal job is keyed by user, with exact
  account/selection revision and group. Insert/replace/delete in the SAME
  serializable transaction as credential state, consent events and progress.
  GET preparation reconciles a missing legacy task after validated session;
  it never resets a current success. Replacing or deleting credentials removes
  the old current task (no unapproved historical personal job retention).
- Priority 100 for all registration tasks, descending priority / available time /
  stable key. Worker alternates PG/YDB so neither class starves. PG claims via
  FOR UPDATE SKIP LOCKED; YDB claims in the existing native serializable runner.
  Each claim commits before any adapter call. UUID lease token + generation +
  attempt + deadline fence updates and receipt publication. 120-second lease,
  five attempts, bounded exponential retry, terminal failures visible; expired
  leases reclaimed by another worker. A crash on last attempt fails visibly.
  No exactly-once source I/O promise. The current bounded candidate scan does
  not imply indexed queue scalability; revisit indexes/lease heartbeat before
  high-volume or long-running collectors. Adapter must honor generation and
  idempotency when storing the actual datasets; no source writes implemented.
- Stage waiting / collecting / persisting (receipt commit) / done, sanitized
  fixed error codes. Unknown commit never automatically reruns the adapter or
  claims rollback. No secrets in queue/status/logs; no user IDs in shared PG.
- The worker entrypoint accepts explicit BootstrapAdapters injection in the
  existing synthetic test gate. With no approved adapter it remains idle and
  does not consume attempts or create fabricated receipts. Runtime wiring of
  agent 00/05 sources is a later separately approved task. Tests inject fixtures;
  no public endpoint can set a receipt, verification, role or membership.

## Final gate
- GET /registration/preparation shows actual durable statuses; no invented
  percent. POST /registration/complete accepts only {} and requires session
  cookie + context, name/selected group, shared successful receipt, current
  personal successful receipt, current two consents, verified own LK, independent
  group enrollment, current matching agent-06 authorization revision, active
  PG binding and unexpired matching YDB member evidence (binding/selection/
  authorization/member epochs, policy, no pending invalidation).
- Completion marker is historical onboarding, never unrestricted permission.
  Product scope is computed from current facts; require_product is the shared
  server guard for future product routes. All existing cookies are registration
  identity credentials. No actual product endpoints added. Cross-store check:
  PG snapshot, validated serializable YDB read/commit, PG reread; if shared
  snapshot changed no positive access response. Cannot claim an instantaneous
  distributed atomic authorization or permanent permission; future mutations
  must revalidate at their authorization boundary. Unknown completion commit
  reconciles marker on retry; no compensating delete.
- A completed user's fresh Telegram login returns completed without repeating
  profile/group setup. If membership/consent/LK or data is no longer valid,
  access_scope becomes registration; durable completion stays true. Canonical
  /auth/telegram, /registration/state, /registration/preparation and
  /registration/complete are authoritative. Feature-specific Telegram/LK
  responses remain non-authorizing. Frontend owner implements recovery UI.
- Synthetic worker result publishes verification/enrollment through existing
  agent-06 prerequisite table and updates LK verified_revision, atomically
  with personal success receipt. Installer entitlement is FALSE by default:
  independent entitlement is required via agent 06/00's approved policy, not
  inferred from being first student. The test explicitly injects that fixture.
- The old process-local test KEK limitation is unchanged. Real source/auth
  module (agent 00) requires durable key management, current consent check and
  approved credential broker before use. No real user data, SDO or Telegram
  message history.

## Acceptance
Native disposable YDB and PG tests cover shared deduplication including after
success, personal generation/cancel, concurrent claims, expired lease reclaim,
stale result, unknown personal and final commit before/after actual commit,
invalid source receipt, guarded completion, new app login and targeted
membership loss. Existing regression tests retained; old schema-count assertions
expanded for exact new tables, v1-v4 checksums immutable, partial v5 DDL recovery.
Run all three CI on this PR and compare baseline test IDs. No deployment.
