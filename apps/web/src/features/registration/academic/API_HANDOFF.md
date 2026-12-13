# Agent 02 | SG-FE-007 — API handoff

Base: agent 04 exact SHA 7b77d38a38c7015028fac1d6aacd3cb5e4c814ef.
Visual PR #10 remains pinned at e60007c5a903977a41a0b3ebeb2ee4e105927486.
No visual/controller changes, no canonical schema changes, no runtime mount.
The API module uses the generated operations and existing API transport,
state decoder and registration state operation. No new dependencies.

## Step 2 integration contract

- Create one adapter per mounted registration controller. Pass the already
  verified RegistrationState and the existing operation AbortSignal.
  Invalidate on session change, logout, disposal; abort with the controller.
  Start operations serially (a newer operation discards any older result or
  error); do not parallelize catalog and state reads with this adapter.
  No second controller, no browser storage, no persistence of session IDs.
- Restore via GET /registration/state on foreground/reconnect, before
  rendering stale group fields or retrying an ambiguous mutation. A reload
  without context uses the existing fresh signed initData exchange.
- If academic_group is null and next_step is academic_group, fetch catalog.
  Select the enabled institution by server ID; RANEPA is the sole seed.
  Empty catalog disables continue, not a hardcoded success.
- Send only institution_id and raw group_code. Backend owns normalization
  and syntactic validation; no claim that the group really exists.
- PUT 200 returns the canonical selected group and university_account step.
  Transition only after verified matching user/context and unexpired state.
  If restore returns a selected group, display it read-only and use the
  canonical next_step; do not offer change or rewind.
- 401, context mismatch or unknown 409, malformed response: hide profile,
  invalidate and reauthenticate. 403 / registration_disabled: gate blocked.
  422 group: inline validation; institution: reload catalog; other invalid
  request: safe generic error. 409 step conflict: restore authoritative state,
  not an automatic overwrite or logout. Group unavailable: show safe error,
  refresh state/catalog as appropriate. Network/503/500 after PUT can have
  committed; restore first, then explicit retry of the same key if needed.
  No automatic mutation retry, no raw server error message in UI.
- Restoration may race a still-running write even after abort. A null result
  is only an observation at read time; same-key retry is idempotent and a
  conflicting choice cannot replace the first committed choice. Session
  checks remain server-owned. A stale completion is discarded, never proof
  of rollback. No membership, LK verification, completion or access implied.
- Host maps adapter errors to view props and owns navigation, pending state,
  haptics, timers, cancellation and safe field reset. No visual integration
  before agent 00/01 coordinate accepted components and shared controller.

## Step 3 plan only — no executable adapter

Read agent 05 proposal at 435d73897bcec45c3a7bbd7e23c341f6b580cb30:
docs/SG-BE-004_UNIVERSITY_ACCOUNT_STORAGE_PROPOSAL.md. It is approved for
isolated implementation, not a mounted canonical contract. Recheck exact
integrated SHA, generated DTOs and integration CI before writing any client.

- **Open step:** GET /registration/university-account + GET /registration/university-account/consent; reuse verified session/context
- **Consent 1:** Independent university_account_storage affirmative action; use server document version/digest
- **Consent 2:** Independent university_account_access affirmative action; use server document version/digest
- **Continue:** PUT /registration/university-account with login/password, expected_revision, operation_id, exact two purpose/version/document_sha256/accepted entries
- **Restore:** GET account status and canonical registration state; no login or password in response
- **Delete / withdraw:** DELETE with If-Match quoted revision and X-Operation-ID; explicit confirmation, both LK consents withdrawn, state re-read
- **Save success:** saved + not_verified; next_step bot_connection only from authoritative state; no success verification icon
- **Retry:** Reconcile via GET first; same logical operation uses same operation_id and revision; changed credentials or consent intent is a new operation after reconciliation

Detailed rules:

- Separate two unchecked controls; display actual server-owned documents and
  explicit synthetic designation; never substitute placeholder text for a
  legal document or infer acceptance from the other checkbox.
- Stale documents / university_consent_required: reload documents and clear
  affected affirmative choices. Revision conflict: re-read state, do not
  overwrite silently. Operation ID conflict: reconcile, do not blindly retry.
  Session mismatch: discard results and clear sensitive memory.
- Use only transient form memory; clear password on submit/cancel/unmount
  and context switch. Do not retain it for retries, do not log it or store
  it in URLs, browser storage, analytics or traces. After ambiguous commit,
  re-read first; if still unsaved, explicit reentry and reconciliation with
  operation ID rules. Do not invent a credential retrieval endpoint.
- Login/password byte validation and exact password preservation follow
  final contract, not frontend guesses; no login/CAPTCHA/SDO verification.
- Deletion UI, status labels and confirmation text require owner agreement.
  Full access remains blocked pending trusted university verification and
  membership; no client-supplied verified flag.
- Open question for joint integration: exact final account state fields,
  error codes, revision and retry semantics, shared progress transition,
  document rendering and the final accepted visual composition.

## Tests

Run npm test from apps/web. The isolated Vitest suite exercises existing
transport with synthetic responses; no external traffic or actual user data.
Full Frontend CI and staging verification use existing workflows.
