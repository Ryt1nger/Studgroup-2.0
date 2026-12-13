# SG-BE-005 — Agent 06 implementation handoff

Status: isolated implementation committed; integration and database acceptance blocked pending shared prerequisites. Draft PR #13. No deployment, no real Telegram API, webhook, token, message collection or cloud operation.

## Implemented

- Domain and application: 10-minute single-use random token capped by session expiry, SHA-256 digest storage, synthetic candidate event, explicit candidate confirmation, administrator/creator check, bot administrator plus can_manage_chat, five-minute membership evidence.
- Enrollment and prerequisite proof are separate explicit trusted internal assertions. Saved LK credentials alone never constitute proof. Synthetic provider and service are disabled/deny by default; no public fixture or enrollment override endpoint.
- One active attempt per group, unique group/chat binding, durable two-phase operation with exact operation recovery before replacement, epoch/CAS checks, event replay protection and bounded pending-event reconciliation.
- Loss of bot or rights retains immutable chat binding; fresh verification restores only that same chat. No elevated application role. All public DTOs keep registration_complete=false and access_scope=registration.
- Feature router exposes the five approved operations at /registration/telegram-connection, /attempt, /confirm, /verify. launch_url=null in the synthetic slice. Not mounted in common application.
- PostgreSQL adapter uses the existing Database transaction mechanism. YDB adapter uses the existing native serializable transaction runner. One membership table in YDB; no second membership model.

## Integration ownership (Agent 00 / Agent 04)

1. Integrate Agent 04's academic group schema and active-group interface (published in PR #14, commit 1b0e2045b49dbc40cda49d9dcfc76b3f6ddd54e0, docs/SG-BE-003_SHARED_INTERFACES.md). Keep group selection distinct from verified enrollment. The boundary accepts RegistrationService.require_active_group(repo, token, context) and get_group_selection(repo, user_id), using group.id and version. Original cookie/context is checked within dependent YDB transactions. The internal synthetic event resolver uses stored attempt/session identity, not user-supplied identity.
2. Connect PostgreSQL revision 0003_telegram_connection.py after 0002_academic_groups. The predecessor is intentionally absent from the pinned base; no fake predecessor or revision rewrite. Import storage.telegram_connection_models into common metadata discovery. Downgrade refuses nonempty tables; do not apply on real databases.
3. Register storage/ydb_migrations/0004_telegram_connection.yql after reserved v2/v3 migrations, with its exact file SHA-256 in the shared manifest. Blob SHA: 68dbcd10f206efc59639fbee1fad86389d8a9230. Common schema parser/verification must support composite primary keys, signed Int64, Bool and existing nullable columns. Keep one shared runner; do not bypass schema validation. The feature adapter requires v4. No automatic migration or destructive rollback added.
4. Only in the approved synthetic fixture, construct SyntheticConnectionBoundary with the shared registration service, YdbStore, PostgreSQL repository, fake TelegramPort, explicit synthetic enrollment provider, and enabled=True. Wire app.state.telegram_connection_factory = boundary.for_request. Mount api.telegram_connection.router; include CONNECTION_PATHS in the common registration route allowlist and regenerate canonical OpenAPI under Agent 00 ownership. Without injection, requests fail closed. No live event ingress.
5. Run full lint/type checks and API/DB integration on disposable local PostgreSQL/YDB after the migration chain and shared wiring are present. Verify concurrency, uniqueness, rollback/ambiguous commit, schema and route contracts with actual adapters; the in-memory tests are not DB acceptance.

## Verification

At source commit b9b36d5888770e280bca771c45807c7a8246f226, exact Git blob hashes were reproduced locally:
- domain/telegram_connection.py: 0ac9b3bb4dc42e65c2899721e0ec58f95ec4abcf
- application/telegram_connection.py: 9228007e50850b13660005464c0cf2f83b101d60
- tests/test_telegram_connection_domain.py: ed4b241bde9e41e19ff8525780218f71d4094f07

Python 3.13.5, pytest, isolated local files, no DB/network calls: **35 passed in 0.17s**. Atomic fakes model the port contracts; they do not prove actual DB transaction behavior. Full project suite, type check, actual schema applications and mounted HTTP tests not completed.

GitHub Actions for source commit: Staging delivery smoke #37 and Frontend CI #104 failed on DB startup: KeyError: '0002_academic_groups'. Backend workflow not reported for this SHA. Integrate the genuine predecessor instead of weakening the migration chain.

## Additional decisions and limitations

- Member departure or negative membership observation conservatively invalidates all membership evidence for the affected chat via epoch bump; no other membership row is deleted. This avoids accepting stale positive evidence but can cause additional rechecks for unrelated students. Review the tradeoff with Agent 00 before a production design.
- Pending invalidation recovery processes at most 16 operations per drain; excess stays durable and blocks positive evidence. Each native transaction is bounded by the existing runner; end-to-end multi-phase timeout requires integration review.
- No live proof of enrollment exists in this slice. No production authorization or registration completion implemented; positive evidence is not an access grant. External revocation timing and real Telegram event ingestion are outside this task.

Shared migrator, ORM configuration, RegistrationState, common router and canonical OpenAPI were not edited by Agent 06. Keep this PR draft until integration and acceptance are complete.
