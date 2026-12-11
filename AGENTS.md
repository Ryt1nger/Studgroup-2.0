# AGENTS.md

## Project

You are working in **StudGroup 2.0**, a clean rebuild of the StudGroup platform.

Before changing code, read:

1. `README.md`
2. `docs/DEVELOPMENT_RULES.md`
3. `docs/ARCHITECTURE.md` and `docs/REGISTRATION_FLOW.md`
4. Any more specific `AGENTS.md` in the directory being changed.

## Mandatory operating rules

- Treat `Ryt1nger/Studgroup-2.0` as the only writable product repository.
- Treat `Ryt1nger/StudGroup` as read-only legacy reference material.
- Do not touch existing Render resources without explicit owner approval.
- Do not make destructive repository, database, infrastructure or data changes without explicit approval.
- If a request conflicts with project rules or an approved architectural decision, stop, explain the conflict and request permission before acting.
- Preserve user and teammate changes. Never overwrite unrelated work.
- Keep every task in a dedicated branch and Pull Request. Do not develop directly in `main`.
- Never commit secrets, credentials, cookies, tokens, private keys, real sessions or production personal data.
- Prefer root-cause fixes. Do not create duplicate “final”, “fixed” or fallback implementations.
- Any bug fix must include a regression test when technically possible.
- Any schema change must include a migration and rollback/risk notes.
- Any API change must update the shared contract and documentation.
- Run the relevant lint, type-check and tests before reporting completion.
- A local-only result is not complete; the final change must be visible in GitHub.

## Architecture workflow

1. Confirm the user scenario and acceptance criteria.
2. Confirm entities, ownership, permissions and personal-data boundaries.
3. Define or update the API contract.
4. Implement backend behavior and tests.
5. Implement frontend behavior against the contract.
6. Run integration/E2E verification.
7. Document the result and remaining risks.

Backend and frontend may work in parallel, but they must not invent conflicting contracts.

## Initial delivery order

1. Shared repository and tooling foundation.
2. Backend foundation.
3. Frontend foundation.
4. Telegram-based registration and authorization.
5. Public schedule.
6. Personal schedule and personal-cabinet integration.
7. Academic tasks and materials.
8. Telegram ingestion and background AI analysis.
9. New SDO integration.
10. Built-in AI assistant and later modules.

## Registration baseline

The first end-to-end feature supports two paths. RANEPA is the sole supported institution at launch; one linked chat per academic group; student is the only student-facing role. Both paths require applicable separate legal consents and verified connection of the student's own university account before full access. No live integration without approval. Screen order follows approved designs.

- First member: `Telegram → identity → institution + academic group code → create academic group → add bot to group chat → grant rights → verify → active membership`.
- Later member: `Telegram → identity → same institution + group code → find academic group → verify Telegram chat membership → active membership`.

The academic-group key is `(institution_id, group_code)`. Group code alone is not globally unique and is not sufficient authorization. A later member receives shared group data only after backend verification that their `telegram_user_id` belongs to the linked Telegram chat.

Use `telegram_user_id` as the stable Telegram identifier. Never use `username` as a permanent identity key. See `docs/REGISTRATION_FLOW.md`.
