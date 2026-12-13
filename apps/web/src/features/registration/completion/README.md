# SG-FE-005 — completion presentation

This module contains controlled presentation states only. Do not mount it in
the registration controller until Agent 06's API contract and Agent 00's
integration plan are approved. No Telegram SDK, calls, URLs, timers or storage.

- `install`: instructions, open Telegram intent, verify intent.
- `membership`: previously connected group, verify membership without install.
- `checking` / `check-error`: waiting, network, missing bot, permissions,
  missing membership; retry explicitly.
- `connected`: display only after an authoritative confirmation.
- `preparing`: task statuses supplied by the owning view; no timer or percentage.
- `ready`: display only after authoritative completion of every registration
  prerequisite. Even four completed preparation tasks do not change this state.

The shared RegistrationFrame, StepHeading, PrimaryAction, TextAction and
LivingMatter are reused. The optional frame motion properties follow Agent 01's
published interface; the pinned baseline accepts them via object spread but
does not yet use them. The shared entry class provides baseline animation;
Agent 00 must review the final combined motion and exact approved logo assets.
No new particle renderer or logo is provided.

Isolated test fixture is under tests/integration/completion.html, only used in
Vite dev. The state query is test-only. Run from apps/web after npm ci:

```sh
npx playwright test --config playwright.integration.config.ts --grep "Registration UI completion"
```

Screenshots and video are recorded by the browser tests in test-results.
No fixtures are imported by the production entry.
