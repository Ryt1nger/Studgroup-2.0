# SG-BE-FINAL-BOOTSTRAP — shared interface checkpoint
Agent 04, base 2a6c408f4a63a3e648748b7481c79416e37502dc. New architecture, no old collectors/queue/scheduler.
Only isolated synthetic adapters; no source-specific implementation or live calls.
Agent 00 owns LK authentication, 05 owns personal result adapter, 06 owns Telegram
evidence. Agent 04 owns orchestration, final access, progress, shared migrations,
canonical OpenAPI. This interface is published before implementation.

## Agent 03: HTTP
- GET /registration/preparation -> PreparationState (authenticated existing cookie
  + X-Registration-Session-ID, no query params). Fields: shared, personal
  (JobStatus each), registration_complete: bool, access_scope: registration|product,
  can_complete: bool, blockers: list of stable codes.
- JobStatus: status = not_started|queued|running|retry_wait|succeeded|failed;
  stage = waiting|collecting|persisting|done; attempts: int; error_code: str|null.
  No fake percentages, no raw exceptions, no other user's jobs.
- POST /registration/complete strict empty JSON {} -> RegistrationState. 409
  registration_preparation_required until all server prerequisites are met.
  503 for dependency failure. Idempotent. Do not send confirmation flags.
- Auth/state preserve existing shape; registration_complete and access_scope
  become dynamic. New next_step values preparation and completed. Completed
  is durable onboarding, not permission by itself. A completed user may have
  access_scope=registration when current evidence is stale; show recovery,
  not a new identity/name/group registration. No public progress mutation.

## Agent 05 / 00: worker adapter port
PublicTask(group_id: UUID, institution_id: str, group_code: str)
PersonalTask(user_id: UUID, group_id: UUID, institution_id: str,
             selection_version: int, account_revision: int)
PublicResult(data_revision: str)
PersonalResult(data_revision: str, verification_revision: str,
               enrollment_revision: str, confirmed_group_id: UUID,
               individual_schedule: bool, attendance: bool, performance: bool)
BootstrapAdapters.public(task: PublicTask) -> PublicResult
BootstrapAdapters.personal(task: PersonalTask) -> PersonalResult
Adapter calls occur OUTSIDE retryable DB transactions. Inputs are references,
not plaintext LK credentials. The credential broker/auth module is Agent 00's
separate responsibility. Results are trusted internal receipts for durable
data; no source parsing/schema or live retrieval until approved. Real adapter
must commit data in correct DB idempotently and return versioned receipt; empty
data is valid only when explicitly confirmed by approved adapter. Success
requires login/independent group confirmation and all three datasets confirmed.
No SDO or Telegram history. No client-set verification or membership.
Runtime default adapter denies; explicit synthetic adapter injection in tests.
Use task identity/revision as idempotency key; worker execution is at-least-once,
not exactly-once. Stale task cannot publish evidence or overwrite current data;
actual adapter persistence must enforce generation fence, not just worker receipt.

## Agent 06: evidence
Reuse current_prerequisites and authorization_revision from accepted integration,
including exact account/selection revisions, both current consent events and
independent verification/enrollment. No role for first student; installer
entitlement must be explicit, not inferred from selection. Existing membership
evidence, member epoch, binding revision/epoch, policy and expiration remain
authoritative. Final guard reads these, never creates fake evidence or treats
group status active as membership. No second Telegram adapter.
Product scope is a current server authorization decision, not a stored
unrestricted session; re-evaluate on every future product request. Existing
cookie remains identity/session credential. No real product API in this task.

## Storage / migrations (reserved)
PG 0004_registration_bootstrap after 0003_telegram_connection: one shared
initial job per group, status/lease/fence/attempt/error/receipt; no personal IDs.
Create-or-get public job in same PG transaction as catalog lookup/create.
Reuse current success; no invented refresh TTL or periodic source collection.
YDB 0005_registration_bootstrap: personal job per user+account generation,
durable completion marker, explicit current result receipts. Enqueue in same
native transaction as saved LK + consent; cancellation/fencing on update/delete.
Existing v1-v4 bytes/checksums immutable. No automatic startup DDL.
Worker claims priority registration jobs using confirmed leases, retries
transient failures with bounded backoff, reclaims expired leases after restart;
only matching lease token/generation may publish results. No compensation delete
of shared data. No hard end-to-end SLA or exactly-once external I/O promise.
Synthetic-only gate stays closed elsewhere. Actual source adapters, data
formats, freshness policy, durable production key provider are separate gates.
