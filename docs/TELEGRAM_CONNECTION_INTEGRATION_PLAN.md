# SG-BE-005.1 — Agent 06: compatibility and integration readiness

Status: isolated hardening only. No merge, no integration branch, no shared changes.
Accepted Agent 04 commit inspected read-only: 7b77d38a38c7015028fac1d6aacd3cb5e4c814ef.
Agent 06 source checkpoint: 75acba0cc30c8fa986d808c3f9a486028ff17d9b. Supersedes outdated integration notes in the earlier implementation handoff.

## Compatibility

- Genuine PostgreSQL 0002_academic_groups exists with the expected private schema, UUID key, and lifecycle statuses. The 0003 down_revision is unchanged. No stub.
- Agent 04's require_active_group(repo, token, context), get_group_selection(user_id), group.id, version, and native transaction runner are compatible with the structural boundary. Shared auth and group selection are revalidated in each dependent transaction. The internal recovery resolver checks the persisted original session using the existing repo.auth and selected-group read; it is not a public authentication bypass.
- Accepted YDB parser supports composite PK, Int64, Bool and exact nullability. Static comparison of all 7 v4 table definitions against its grammar passed. Actual metadata verification and YDB SQL execution are pending integration.
- Updated draft v4 YQL exact SHA-256: c146bd352c307da93add24412a5f610d6d2f4b3771dfa25d4eae9f8565802633 (Git blob de22dfffc92940c6d2f61431b32e61c4436c1f63). Register only after the accepted v3; recheck checksum if file changes before acceptance.

## Hardening

- Pending attempt is checked before issuing a new token even if PG already committed. Rotation of a non-authorized attempt by its owner in the same session invalidates prior digest/candidate; reissue cannot overwrite PENDING. Other students see pending without candidate details.
- New internal authorization_revision (64 lowercase hex characters) binds token and membership evidence to the exact trusted authorization generation. It must change on enrollment proof/account replacement or either consent revocation/regrant, using canonical non-secret revisions, never passwords. This provider contract is proposed for Agent 00/05 review; current fixture explicitly injects synthetic versions, default denies. A selected group or stored LK credentials never prove enrollment.
- Recovery re-reads original session and proof. Known revoke/expiry disallows a new binding; exact already committed result can be reconciled, but cannot grant evidence to an expired/revoked caller. For no-new-write terminal outcomes the PG repository records a group/chat/operation-only rejection tombstone in the same locked transaction; a stale concurrent retry cannot recreate it. The draft PG 0003 and own metadata include this table. No personal IDs in PG.
- Consent/session rechecked after observation and before shared restore and final evidence. A race after the original authorization check and before a committed PG write cannot be made atomic across stores; committed binding is retained, no evidence for revoked original, and future access remains registration-only. Positive state revalidates session/proof/evidence again. No claim of instantaneous external revocation.
- Proposed 8s monotonic total handler budget; nested confirm -> verify and pending-event recovery share it. Each YDB phase passes min(remaining, 3s) to the existing runner. PG SQL uses remaining-time statement/lock limits (max 3s per statement), before/after checks and no new pool. A late commit can be real; timeout never claims rollback. This is a cooperative budget, not a hard socket/pool/commit timeout. Review measured local timings, pool wait, connection acquisition and rollback/commit budgets with Agent 00; the 8s value is a proposal, not a measured SLA.

## Verification

A separate local pytest review harness (Python 3.13.5, synthetic fakes, no cloud/Telegram/DB) ran against the exact Git blobs copied and verified from source checkpoint:
- domain/telegram_connection.py ef59eaae395839281a5efa86d844c897f775b0d6
- application/telegram_connection.py b117df0d2508185dca5420213c03467c5bc21fce
- application/telegram_connection_budget.py cb01a4237c62a69eb88d1de3afe736f750e2ba99

16/16 passed (repeat 0.20s): token rotation with lost ACK; rotation vs confirmation; pending blocks reissue; original consent/session/revision invalidated before/after PG commit (6 cases); regrant does not resurrect evidence or candidate (2); two chats race; consent/session loss during observation (2); deadline after committed bind; nested deadline/phase cap.
These are independent targeted local checks, NOT a run of the entire repository pytest file. The repository test module now includes 12 additional test functions (17 parameterized cases) and updates prior expectations. Full repo pytest, Ruff, mypy, migration round trips, native adapters, HTTP and actual DB concurrency are not yet verified.
Source checkpoint CI: Staging delivery smoke run 49104361075 and Frontend CI run 49104361098 failed at isolated DB startup with KeyError: '0002_academic_groups'; verified both job logs. This is the known missing predecessor in the unmerged task branch. No Backend foundation run reported for this checkpoint. Do not repair by modifying 0003 down_revision or copying a stub.

## Authorized next integration (only after Agent 00 grants branch permission and accepts Agent 05 integration SHA)

1. Receive exact accepted integration SHA including real PG 0002, YDB v1-v3 and shared LK/consent interfaces. Check clean base, accepted manifest/checksums and current CI. Create a separate branch from that SHA only; transplant Agent 06-owned changes, no merge into common or other agents' branches.
2. Review exact provider contract with Agent 05/00: explicit synthetic enrollment + prerequisites, stable non-secret authorization generation covering both consent records and account/enrollment revision, revoked/expired result. No production verifier and no public test bypass. Shared identity is authoritative. Freeze agreed progress transition: never finish registration or grant full access.
3. Apply PG 0003 after genuine 0002, register own metadata and v4 manifest entry after v3 with verified checksum. Use only disposable local PG/YDB; check migration fresh/upgrade from v3, repeated migration, exact metadata, rollback protection, no personal data in PG. Shared runner already supports composite keys/Int64/Bool; do not rewrite it unnecessarily.
4. Compose actual local YDB/PG adapters with existing transaction boundaries, inject only synthetic TelegramPort/fixture proof, register feature router and allowlist, update canonical OpenAPI/generated types under explicit integration approval. Test cookie/context, origin, no-store, strict DTOs, wrong candidates, no chat-ID leakage and registration-only access. No external Telegram calls.
5. Run complete backend lint/types/Pytest, native two-session PG/YDB concurrency/fault injection at every commit boundary, migration roundtrip, HTTP/gateway smoke, frontend contract check, Staging delivery and Backend/Frontend CI. Measure deadlines and verify pending recovery after process restart. Report exact SHA, CI run IDs, errors and logs. Remain Draft until Agent 00 accepts.
6. Before real operation: address-specific member invalidation. In YDB, map the confirmed Telegram identity to the existing internal user and maintain an individual member observation generation bound to group/binding revision. A member departure updates only that generation/evidence in one serializable transaction; stale in-flight positive result must CAS both per-member and shared bot generations. Bot removal/permission loss still bumps shared chat generation. Unknown identity/event remains conservative chat-wide until reconciled. This plan is not implemented in the current slice; no raw identity or member list in PG.

No real resources, token, webhook, Telegram request, cloud operation, shared file edit or branch merge. Keep PR #13 Draft.
