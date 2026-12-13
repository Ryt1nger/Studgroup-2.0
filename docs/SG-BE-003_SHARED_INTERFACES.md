# Agent 04 — shared registration infrastructure handoff (SG-BE-003)

Approved contract PR #14, fixed base ba07a77a6a244859e990a3c6e9e617193df1dca8.
This first implementation commit publishes the shared server interfaces, not the
dependent operations for LK or bot. Agents 05/06 use these exact interfaces;
do not change the canonical OpenAPI, migration runner, shared progress, router
registration or YDB v1/v2 schema independently.

## Session and selected group
- `RegistrationService.require_session(repo, token, context) -> AuthSession`
  existing checks, no cookie-only bootstrap; use inside the transaction
  that performs a dependent mutation, never trust user_id from input.
- `RegistrationService.require_active_group(repo, token, context)
  -> tuple[AuthSession, AcademicGroupSelection]` checks session and validates
  current persisted selection (409 registration_step_conflict if absent).
  It does **not** prove membership, LK verification, or provide product access.
- `RegistrationRepository.get_group_selection(user_id: UUID)
  -> AcademicGroupSelection | None` validates ownership/invariants for the
  user derived from the active session. Do not expose this as arbitrary
  user_id lookup to a client.
- `AcademicGroupSelection.group: AcademicGroup` with `id: UUID`,
  `institution_id: str`, `group_code: str`. `version: int` is 1 for the
  first immutable selection, `selected_at: datetime` UTC.
  Use (user_id, group.id, version) for a dependent operation binding;
  after any external computation revalidate active session and the same
  selection/version in the final YDB transaction. Never hold a YDB tx
  over external I/O. No group change is supported.
- `RegistrationStore.run_transaction(callback, *, deadline: float | None = None)`
  uses the existing bounded Serializable runner (3s per phase, <=3 attempts);
  deadline is a monotonic upper budget, not wall-clock timestamp. Callback
  cannot have external side effects. No nested retry or external call.
- `RegistrationRepository.confirm_group_selection(user_id, group, now)`
  is owned by agent 04, insert-only, advances academic_group -> university_account
  atomically. Use only after confirmed PG create-or-get; agents 05/06 must not call it.
- `RegistrationState.academic_group` is null until selection; the shared
  HTTP DTO contains required-nullable academic_group and enum university_account.
  Name changes do not regress any completed step.
- Agent 05/06 define feature routers using existing `RegistrationRoute`,
  `gate`, `service`, `cookie_token`, `context_id`, `responses`,
  `success`, `context_schema`, `dto` in api/registration.py. Publish
  module routes and exact method/paths for Agent 00/04 to register in main
  and REGISTRATION_PATHS. No duplicate auth router, storage or middleware.
  Later steps and their atomic progress transition ports are not approved
  by this commit; coordinate the exact next enum/transition with Agent 00.

## Schema
v1 unchanged bytes/checksum. v2 adds registration_academic_groups, including
immutable selection_version Uint64=1, selected_at UTC. Ordered immutable
manifest of migration files; strict contiguous ledger, no repair of recorded
missing tables, only additive unrecorded DDL, exact metadata before version
record. Runtime requires full ledger. One migration operator, no DDL at
startup; future additive versions allocated by Agent 00/04.

## Status
Interface publication checkpoint. No LK, bot or member operations; no live
resources. Canonical OpenAPI/type generation and full CI follow the approved
own SG-BE-003 implementation in this PR. Do not treat this intermediate
commit as a standalone release.
