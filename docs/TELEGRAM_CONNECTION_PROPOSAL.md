# Agent 06 | SG-BE-005 — Telegram group connection and membership

Status: PROPOSAL — architecture approval required; not implemented.
Base: ba07a77a6a244859e990a3c6e9e617193df1dca8.
Integration base: chore/integration-registration-ydb (PR #8).
Owner: Agent 06. Dependencies on Agent 04 are mediated by Agent 00.

## 1. Scope and existing baseline

At the pinned SHA, registration has only display_name and academic_group steps,
RegistrationStore/RegistrationRepository are YDB-backed, the only PG migration
0001_foundation creates no product tables, and canonical OpenAPI has identity,
profile, state and logout. The identity contract and YDB proposal have historical
PG wording; current YDB-only identity implementation and README govern storage.
Do not modify those documents, shared routes, DTOs, controller, migrations,
canonical OpenAPI or Agent 04 files in this proposal.

Implement later only the connection/membership domain service, synthetic Telegram
adapter and its isolated tests after approval. No message ingestion, notifications,
AI, live Telegram requests/webhook, production, real credentials or cloud changes.
Even a successful connection returns registration_complete=false and
access_scope=registration. Existing test gate is inherited, closed by default.

## 2. Boundaries and proposed logical data model (not DDL)

| Source | Logical record | Keys and important attributes |
|---|---|---|
| PostgreSQL | academic_groups (Agent 04) | group_id UUID PK; unique (institution_id, normalized_group_code); status; binding revision or version |
| PostgreSQL | telegram_chats | group_id unique; telegram_chat_id signed BIGINT unique; chat_type group/supergroup; binding_revision; linked_at |
| PostgreSQL | bot_installations | group_id PK/FK; installation state, permissions_policy_version, verified_at, observation_revision, operation_id opaque random UUID unique |
| YDB | connection_attempts | attempt_id UUID PK; user_id, auth_session_id, group_id, selection_revision, token_digest (32 bytes), expires_at, state, candidate_id, candidate_chat_id signed Int64, candidate_label nullable, operation_id, created_at |
| YDB | connection_token_keys | token_digest PK -> attempt_id; strict INSERT; no raw tokens |
| YDB | active_connection_attempts | group_id PK -> attempt_id; guard for one first-member attempt (ownership and takeover require Agent 04 policy) |
| YDB | membership evidence | (user_id, group_id) PK; verified binding_revision and observation_revision, state, checked_at, expires_at; optional operation_id; no duplication of Agent 04 membership entity |
| YDB | connection operations / event dedup | operation_id PK and (bot_namespace, update_id) PK respectively; minimal status, attempt association and safe timestamps; no raw updates |

Names/placement are proposed logical responsibilities, not permission to create
tables. Prefer extending the canonical membership entity owned by Agent 04
instead of another membership table. YDB owns user UUID, Telegram user ID,
tokens, user-to-group membership and registration progress. PG owns group,
chat and shared bot installation; no user UUID, Telegram user ID, session ID,
token digest or member list in PG. Chat ID and group UUID are group references,
not credentials. PG stores only opaque random operation_id for idempotent
cross-store reconciliation; its indirect linkability requires Agent 00 approval.
No cross-store FK or distributed ACID promise, no dual-write of personal records.
Any candidate label is transient, plain text, restricted to the owner in YDB,
not stored in PG; retention and deletion policies require approval.

## 3. First-member flow (proposal)

1. Resolve cookie + X-Registration-Session-ID through existing registration
   service; validate session, test gate, consent, current selection and revision,
   Agent 04 first-member connection entitlement. Require prior registration
   steps (including the approved LK prerequisite if step 4 follows LK).
   No group/user/chat identifier supplied by frontend determines authority.
2. Issue 32 CSPRNG bytes encoded base64url without padding (43 characters);
   store only SHA-256 digest and scope to authenticated user, session, group,
   selection revision and test bot namespace. Proposed TTL 10 minutes, capped
   by session expiry. One outstanding attempt per group; same owner can rotate
   unclaimed token (previous invalidated), no rotation after commit authorization.
   Response loss before receipt -> explicit reissue; GET never returns token.
   No token in logs, analytics, storage, generic API URL, or error response.
   Proposed Telegram link only: https://t.me/<configured-test-bot>?startgroup=<token>.
   During synthetic-only phase use non-navigable fixture or return null link;
   no real bot username or token. Frontend contract for fixture needs approval.
3. Telegram startgroup delivers a group /start payload; my_chat_member alone
   is NOT proof of token or initiating actor. Accept an explicitly addressed
   start command only from a trusted synthetic event adapter, with non-bot,
   non-anonymous sender ID matching the server-side Telegram identity and
   actual group/supergroup chat ID. Reject private chats, channels, forwarded
   or sender_chat messages, absent actor, malformed payload or wrong actor.
   Check digest, TTL, scope and group ownership transactionally in YDB.
   First valid candidate atomically consumes the token for a single chat.
   Same event/candidate retries are no-ops; same token with another chat fails.
   Wrong actor does not consume token. Do not retain arbitrary group messages.
4. Ask initiating user to confirm the candidate in the Mini App (proposed
   additional safety step). Expose opaque candidate_id and safe plain-text
   chat label to that same authenticated user only. Candidate is selected
   by event, never frontend chat_id. Before confirm, cancellation/reissue
   invalidates the candidate. A group code cannot prove the chat corresponds
   to the academic cohort; confirmation mitigates accidental wrong selection,
   not malicious collusion. Require actor to be current chat creator or
   administrator as an additional proposed safeguard (no elevated app role).
5. Synthetic adapter checks current bot status and permissions, and current
   initiating user membership/administrator status. Require bot administrator
   and can_manage_chat=true; no destructive/moderation rights requested for
   this slice. Proposed policy version telegram-registration-v1. No check
   solely based on cached install event. Bot absent/left/kicked or ordinary
   member fails; insufficient rights fails; unknown/timeout fails closed.
6. After verification, authorize one durable operation via YDB serializable
   transaction: revalidate session, expiry, user, candidate, entitlement and
   selection revision; freeze selection/attempt until terminal outcome.
   Agent 04 must supply an atomic selection/entitlement/freeze interface.
   Never call Telegram inside DB transactions. Persist safe operation intent
   and evidence version; no unbounded retry. Authorization linearizes here:
   revocation after this point cannot grant user access, while already
   authorized group-side commit may finish (policy requires Agent 00 approval).
7. PG single transaction locks group row (or version CAS), requires eligible
   state, reserves unique group/chat mapping, writes installation and advances
   binding/observation revision. Unique constraints on BOTH group_id and chat_id
   are final guards; same operation_id + identical tuple is idempotent, other
   operation or different mapping conflicts. Do not replace existing mapping,
   silently steal a chat, or unlink on conflict. Re-check current observations
   with fencing before marking installation active. If group already bound to
   another chat, reject; a chat bound to another group rejects without revealing
   its identity. Group must not be made active by an uncertain commit.
8. Read committed PG result and verify revisions + status; YDB serializable
   transaction records membership evidence, operation success and releases
   freeze. Before publishing evidence verify session still active, selection
   unchanged, proof fresh; otherwise finalize operation without granting
   membership and require a later verification. No success until both sides
   are known committed. No full access. A later member can only verify an
   active committed installation, not an unconfirmed candidate.
9. On PG/YDB failure or unknown commit return 503 with safe request ID.
   Reconcile exact operation by authoritative reads, not blind duplicate
   writes or rollback of a confirmed group binding. A pending operation keeps
   the selection frozen; bounded recovery on retry/status action plus a future
   approved recovery runner if needed. No new scheduler in this task.
   Reconciliation mismatch -> fail closed and escalate. If fresh verification
   cannot be established, mark connection unavailable; never auto-link a
   different chat. No recovery of raw token.

## 4. Later members and lifecycle

A selected group with an active installation uses its bound chat; do not
issue a token or ask to reinstall. Read current PG binding and observation
revision, then query synthetic getChatMember for the server-derived user
and bot. Valid user statuses: creator, administrator, member, or restricted
with is_member=true. left, kicked, restricted false -> membership_not_confirmed;
unknown statuses or dependency failures -> fail closed. Same checks apply
to the first participant except proposed creator/admin requirement for binding.
Persist evidence in YDB only after revalidating current session and group
selection; evidence is scoped to the exact binding and observation revision.
Suggested freshness 5 minutes, server clock; subsequent full-access policy
must independently revalidate. Do not disclose chat ID/label to unverified
later members or issue evidence for an arbitrary chat.

my_chat_member and chat_member normalized events are trusted synthetic
adapter inputs only. Deduplicate (bot_namespace, update_id), handle duplicates
even after a crash via pending/applied event state, not "seen" before commit.
Do not assume update_id ordering across long inactivity. Relevant events
invalidate evidence or mark installation unavailable before applying a fresh
observation. Use per-binding observation generation and CAS: increment on
invalidation, discard in-flight observations from older generation; positive
events never grant access directly. On bot removal or rights loss mark
installation removed/insufficient_permissions and group connection_lost;
retain the existing unique chat mapping. Member departure invalidates only
that user evidence. No automatic chat replacement, migration of a basic group
to a supergroup, or reactivation policy without Agent 00 decision. Explicit
verification of the same chat after bot restoration is a proposed recovery path.
A real adapter cannot guarantee immediate knowledge of external changes;
no claim of instantaneous revocation. A future authorization gate must check
fresh evidence, current group binding/revision and installation status (no
cached positive fallback). External query timeout/ambiguity fails closed.

## 5. Proposed API contract (NOT active OpenAPI)

Paths below are API-relative (same gateway /api convention as existing routes).
All use existing cookie/context, exact allowed Origin on unsafe requests,
strict JSON extra=forbid, body cap 32 KiB, no query strings, no-store including
errors, safe Foundation error envelope + X-Request-ID, fail-closed test gate.
No new session cookie or access scope. URLs and shared RegistrationState
composition are proposals for Agent 00; do not mount or generate clients yet.
Operations derive current group and identity from session/Agent 04.

| Method and path | Request | 200 response |
|---|---|---|
| GET /registration/telegram-connection | no body | ConnectionState |
| POST /registration/telegram-connection/attempt | {} | AttemptIssued |
| POST /registration/telegram-connection/confirm | {candidate_id: UUID} | ConnectionState |
| POST /registration/telegram-connection/verify | {} | ConnectionState |
| DELETE /registration/telegram-connection/attempt | no body | ConnectionState |

GET is read-only and never extends expiry or performs external calls.
POST attempt only for entitled first member, atomically rotates unclaimed
attempt; subsequent members receive 409 telegram_connection_already_linked
and then use verify. DELETE cancels uncommitted attempt/candidate only, repeat
is idempotent; if operation authorized return 409 telegram_connection_pending.
Confirm is idempotent for same candidate/operation; retries resolve known
commit or safely return pending; no blind retry of unknown commit. Verify checks
current bound chat, not a client-provided ID. All success statuses are 200
with no-store. Proposed enums and strict DTOs:

    ConnectionState {
      group_id: UUID,
      mode: "install" | "verify",
      status: "not_started" | "awaiting_bot" | "candidate_ready" |
              "pending" | "verified" | "expired" | "bot_missing" |
              "insufficient_permissions" | "not_member" | "connection_lost",
      candidate: null | {candidate_id: UUID, label: string | null},
      attempt_expires_at: RFC3339 UTC | null,
      verified_at: RFC3339 UTC | null,
      registration_complete: false,
      access_scope: "registration"
    }
    AttemptIssued {
      connection: ConnectionState,
      launch_url: string | null,
      expires_at: RFC3339 UTC
    }

AttemptIssued launch_url only present for approved Telegram link configuration;
synthetic tests deliver event through fixture with injected token generator,
no public synthetic event route. label length <= 128 Unicode code points,
strip control/bidi characters; render as text, never HTML. candidate visible
only to its initiating authenticated session in candidate_ready. verified_at
only when evidence is current; otherwise null. For other users no candidate
and no internal connection metadata. Mode install for eligible first member
only; non-entitled user awaiting another installer sees verify/not_started
and retry action, not an install link. Confirm accepts UUID only; empty JSON
for other POSTs. Session invalid/context mismatch uses existing 401/409 codes.
All timestamps UTC; chat_id and Telegram user ID are not exposed.

| HTTP | Proposed code | Client action |
|---|---|---|
| 409 | telegram_group_required | complete previous step |
| 409 | telegram_connection_not_entitled | wait for authorized installer |
| 409 | telegram_connection_already_linked | verify membership instead |
| 409 | telegram_connection_pending | retry verification/status after reconciliation |
| 409 | telegram_connection_expired | issue a new attempt |
| 409 | telegram_candidate_invalid | cancel/reissue; no candidate disclosure |
| 409 | telegram_chat_conflict | select correct chat; no automatic replacement |
| 409 | telegram_bot_missing | restore/add bot to intended chat |
| 409 | telegram_bot_permissions_insufficient | grant required administrator access |
| 403 | telegram_membership_not_confirmed | join correct chat and retry |
| 403 | telegram_installer_not_admin | ask chat admin / approved ownership recovery |
| 409 | telegram_connection_lost | restore same bound chat; no relink |
| 503 | dependency_unavailable | bounded retry/status, safe request ID |

Wrong actor/replay/expired event returns internal rejected/duplicate outcome,
not a public endpoint. A wrong candidate owned by another user is indistinguishable
from nonexistent. Existing origin/media/validation/body/disabled errors remain.
Client cannot submit Telegram identity, bot permissions, chat ID or membership.
Exact codes and state/error transitions need common review.

## 6. Internal adapter and completion contract

Proposed narrow TelegramConnectionPort: read_bot_membership(chat_id),
read_user_membership(chat_id, telegram_user_id), normalize trusted synthetic
start/my_chat_member/chat_member inputs; returns strict typed status, rights
and observation metadata. No direct SDK calls, no public event injection
endpoint, no message ingestion or persisted raw update. Agent 00 must approve
future webhook authentication, replay boundary and bot configuration separately.
Use shared identity adapter where applicable; no duplicate identity verification.

Proposed server-only MembershipEvidence: user_id, group_id, binding_revision,
observation_revision, membership_status, checked_at, valid_until,
permissions_policy_version. This is a storage-neutral interface proposal,
not a bearer credential or frontend DTO. verified means identity and current
chat membership established for that group, not completion.

Future finalizer may grant access only when all are true:
- active session and authenticated Telegram identity; profile and selected group;
- separate required valid consents;
- verified own university LK;
- matching current group and active bot/chat binding;
- current, unexpired membership evidence with matching revisions and policy;
- no pending/revoked/invalidated evidence or unresolved dependency failure.
No full product authorization in SG-BE-005. Finalizer and common registration
controller owned elsewhere. If either store is unavailable, no positive result.
No new access token, role or completed status generated here.

## 7. Required decisions — Agent 00 -> Agent 04 -> Agent 06

1. Confirm academic group identifier, normalized group key, first-member
   entitlement/reservation, lease/takeover and recovery policy. Agent 04
   must provide atomic selection revision and freeze/release semantics or
   propose alternative fencing; no independent group creation here.
2. Confirm ownership of shared group status and single membership model,
   and YDB vs PG field placement including opaque operation_id.
3. Approve dual-store saga, revision/invalidation and post-authorization
   revocation semantics; handling of abandoned operation and same-chat recovery.
4. Approve exact screen prerequisite order, explicit candidate confirmation,
   installer admin requirement, minimal rights, TTLs and synthetic UI behavior.
5. Approve API routes, DTO, error codes, integration with RegistrationState,
   and canonical contract generation owner. No change until explicit approval.
6. Confirm retention and eventual production legal/Telegram integration policy;
   not in this slice. Real bot/webhook and message privacy are separately gated.

## 8. Acceptance and test plan (not executed yet)

Synthetic-only deterministic fake clock, random source, event fixtures,
scripted adapter responses and concurrency barriers. Unit tests for token
entropy/encoding, TTL boundary, digest-only storage, wrong actor, anonymous
sender, invalid chat type, wrong candidate, duplicate event, replay in different
chat, rights/membership status matrix, session mismatch and stale evidence.
Integration tests for same group/different chats, same chat/different groups,
same token concurrent candidates, two first members, first vs later participant,
same operation retry, crash after PG commit before YDB receipt, unknown commit,
session revoke/selection change, bot removal/permission loss during verification,
delayed duplicate positive event, member leave, both-store outage and recovery.
Verify no install link for later participant, no raw token/update/user PII in
PG/logs, no registration_complete=true or access_scope escalation even when
Telegram verified, and no test route enabled outside isolated test environment.
Run relevant backend lint/type checks/Pytest, contract validation and CI;
coordinate frontend E2E with its owner after approval. No real network calls,
cloud DB, production data or actual Telegram chat. Proposed DDL not run.

References (public protocol documentation only):
https://core.telegram.org/bots/features#deep-linking
https://core.telegram.org/api/links
https://core.telegram.org/bots/api#getchatmember
https://core.telegram.org/bots/api#update

## 9. Implementation permission

This document is the only proposed repository change. No API, model, migration,
routing, controller, dependency or infrastructure implementation is authorized
by this PR. Keep Draft; no merge by Agent 06.
