# Final academic registration — Agent 02

This module contains the accepted academic visuals and the API adapters from
PR #18, adapted to the fixed server SHA
2a6c408f4a63a3e648748b7481c79416e37502dc. No other production module is changed.

## Agent 01 integration

Use the existing NameStep and createRegistrationApi.save for step 1. The
shared controller remains responsible for the verified state, routing,
auth, resume, logout, session expiry, motion and the one persistent frame.

Create one createAcademicIntegration(client) per controller. It composes
the accepted adapters without a second controller or session store.
Pass AcademicRequest = { state, signal } from the shared controller's
verified canonical state and its current AbortController. Invalidate and
abort on every context change, logout, disposal and foreground revalidation.
Guard publication of all returned results with the host's current request.

- Step 2: loadGroup(request) restores state first and returns registration
  plus catalog when the next step is academic_group. Use AcademicGroupStep
  with registration, catalog, initialGroup, submitting/loading, issue and
  callbacks. onSubmit receives the generated AcademicGroupInput; call
  saveGroup(request, input), publish returned state and route by next_step.
  onContinueSaved routes from confirmed state without another PUT.
  After a write failure, recover via loadGroup before retrying.
- Step 3: loadAccount(request) restores registration, then reads account
  status and current consent documents in sequence. Use UniversityAccountStep
  with registration, account, documents and the same common props.
  onSubmit receives AccountFormInput (login, password, consents array).
  The form clears the password on submit. Call beginAccount(request, "save",
  account) and retain only the returned non-secret operation metadata.
  saveAccount(request, operation, input) performs one mutation, then
  re-reads account and canonical registration progress. Publish those
  snapshots; do not infer a step from the mutation response alone.
- onRemove requires explicit UI confirmation. Call beginAccount with delete
  and removeAccount, then publish recovered state. An absent account is a
  safe no-op; actual removal withdraws both consents.
- On an ambiguous mutation use recoverAccount(request, operation) first.
  This sends no credential payload. Do not retry automatically. Explicit
  reentry of a password for the same intent can reuse the same operation ID
  and expected revision; a changed intent needs a fresh operation ID and
  revision after recovery and explicit confirmation.
- Use groupIssue(error, write) or accountIssue(error, write) to map failures
  to a safe UI issue. onResolve(edit) is not emitted by the forms; field
  edits resolve that locally. onResolve(reload) re-reads state/catalog or
  account/docs, onResolve(recover) uses the recovery operations above,
  onResolve(reauthenticate) invalidates and resets the host session.
  Undefined issues are cancelled requests and must not publish errors.
  When a fresh context is established, clear old group drafts and operation
  metadata. Pass a new contextKey on host resets or foreground restoration.
- Both screens use the accepted RegistrationFrame interface. With agent
  01's composed shell they contribute body/footer to that one shell;
  the base shell also supports standalone rendering. Do not nest an extra
  composed shell. No change to shared motion. The prior visual-only props
  (consentCopy, initialLogin, string-only group submit) are superseded by
  canonical inputs; agent 01 should use this module in place of the old
  academic copy and update the visual-only fixture rather than importing
  both versions.

## Server boundary at the fixed SHA

The group input is the official unique LK code, not the group name.
Backend owns normalization and immutable selection. The save response now
accepts both university_account and bot_connection when a group is present.
The server does not yet verify that the entered code exists in the actual
university system. No client membership or bot inference.

The currently generated account DTO has credentials_status,
verification_status, revision and two independent consent statuses.
Current storage only does not authorize or log into LK/SDO. The documents
are synthetic and the UI explicitly forbids real credentials. A save is
not verification. No current canonical field reports external LK auth
failure, first-time group creation, schedule import or prioritized personal
data collection. There is a separate Telegram connection API owned by
agent 03/06; do not query or infer its decisions from the academic module.
Do not invent routes, DTOs or job statuses. When agents 04/05 publish those
fields, they must update the common contract and backend triggers first.
The old API_HANDOFF and UNIVERSITY_ACCOUNT_HANDOFF are historical; this
README supersedes the earlier step-2 later-step limitation.

## Tests

Run npm test and npm run test:integration -- --grep "Registration UI".
The academic fixtures use synthetic state and data, no actual credentials,
no network to university or Telegram, and no real legal consent.
