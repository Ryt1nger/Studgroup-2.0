# Agent 02 | SG-FE-007.1 — LK API handoff

Base: 3c1d1c041ee474d34ed55ff55937e1841078dd8d. The three accepted academic
files from PR #16 are transferred byte-for-byte, without editing their logic.
No controller, UI, OpenAPI, generated types, design system or workflow changes.

## Integrating the adapter

- Create one instance per verified registration context. Pass AcademicRequest
  using the existing controller's state and abort signal. Abort and invalidate
  on logout, disposal, session/account change or foreground revalidation.
  Serialize calls on this instance; never run documents and state in parallel.
- Read documents and account state; show both independent current server
  consent documents and their synthetic flag. Use makeConsentAcceptances only
  after separate explicit actions for the displayed versions. Never substitute
  a previously accepted status for a new affirmative action.
- Call begin with the latest account status and the chosen action. This creates
  a canonical random operation ID and captures only revision and context
  metadata. Save accepts transient credentials and the generated consent array.
  Delete sends quoted If-Match and X-Operation-ID without a body.
- Clear password in UI immediately on submission, cancel, account change and
  unmount. Do not retain the input, promise factory or a replay payload in any
  queue, storage, telemetry or log. The adapter does not retain credentials
  beyond the active request. JavaScript cannot guarantee string zeroization.
- On network failure, malformed write response, 503 or uncertain cancellation,
  recover with the same metadata after context is verified. Recovery reads
  account and canonical registration state, without sending any credentials.
  These reads are not atomic; do not infer an operation receipt or completion
  from them. An unchanged revision is not proof of rollback; a changed
  revision is not proof of this operation's success. Never automatically retry.
- After reconciliation, a same-intent retry may reuse the same operation ID
  and expected revision with explicitly reentered credentials and exact current
  consents. If the intent changes, use a fresh operation ID only with the
  latest revision and explicit confirmation. Do not silently overwrite.
  Server operation replay returns current status, not the original response.
- Distinguish stale documents (403 university_consent_required) from a closed
  gate. Refresh documents and request separate affirmative actions again.
  Revision/operation/step conflicts require a state read, not logout.
  Unknown 409 or mismatched context fails closed. Never render raw server errors.
- Save returns current account status, not proof of authentication in LK.
  saved/not_verified is not verified. Both consent statuses are independent.
  Navigate only from a fresh canonical registration state; delete may rewind
  bot_connection to university_account. Delete revokes both LK consents on
  removal of a saved account; an already absent account is a no-op.
- All requests stay within the existing synthetic-only registration boundary.
  No live university login, CAPTCHA, actual credentials or cloud usage.

## Integration limits

The transferred step-2 adapter was accepted against agent 04's earlier state
enum. Its save decoder requires university_account exactly; an idempotent
repeat after bot_connection is now allowed by the server but will be rejected
by that adapter. Do not resubmit step 2 after restoring a saved selection.
Coordinate a separate adjustment with agent 00 rather than changing the
three explicitly frozen transferred files in this task.

The account endpoints return no user or session ID. Their authorization is
server-side through the existing cookie and context header. The host must
invalidate and abort before replacing the current context. The new adapter
guards both late successes and failures; recovery additionally checks the
returned canonical identity and group. No independent session controller.

## Tests

Run npm test from apps/web. New Vitest tests use synthetic responses via the
existing API transport, no external traffic. Full CI is the existing suite.
