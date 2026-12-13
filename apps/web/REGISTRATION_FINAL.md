# Agent 01 | SG-FE-FINAL — current integrated test build

Pinned server base: 2a6c408f4a63a3e648748b7481c79416e37502dc.
Accepted visual: 87b6e9dece0462298264cb9406d0ebfa94b662b7.
Accepted adapters: 0f8492aed444594ebacec70d8584a8f5eaab4e72.
PR #20, branch frontend/registration-final. Never deploy live credentials.

## Available server-backed stages

The common controller owns one verified session, abort lifetime and canonical
registration state. The accepted V3 frame and logo persist throughout the
test-only application. Initial intro precedes the synthetic consent screen:
the name is never displayed before the exchange and cookie revalidation.
The real catalog selects the server-provided RANEPA institution; selected
groups cannot be edited or rewound locally. The live form exposes logout
instead of a fictional back mutation. Demo-only back behavior is unchanged.

Step 3 displays both actual synthetic server document texts and versions.
The account adapter uses the exact server digest, consent and CAS operation.
A failed or ambiguous write first recovers from GET, never replays credentials.
An explicit new submission requires fresh choices and reentered credentials,
and uses a new CAS operation against the reconciled revision. The controller
preserves name/group drafts only within the verified context. No credential
login/password is cached in the controller. The form clears its password
on submission and unmount. No local/session storage for product data.

The published state schema has registration_complete=false and
access_scope=registration only. Step bot_connection is a safe pending view
showing the actual account storage and verification status. No invented bot
result, ready screen, full-access route or finalization mutation exists.
The final Agent 02/03 module SHAs and authoritative completion/access
contract are required before wiring completion and the minimal home route.

## Reproduce the actual HTTPS test

Use the existing Frontend CI workflow on the pinned integration branch.
It builds the actual staging Dockerfile, starts disposable PostgreSQL/YDB,
applies both migration sets, creates a disposable synthetic signing key and
TLS certificate, and mounts the separate test assets read-only.

From apps/web with Node 22.16 and the locked dependencies:

```sh
npm ci
npm run contracts:check
npm run format:check
npm run lint
npm run type-check
npm test
npm run build
node scripts/check-production.mjs dist
SG_TEST_ASSET_DIR=/tmp/sg-registration-assets npx vite build --config vite.registration-test.config.ts --mode registration-test
```

The test asset build must be outside dist and never copied into the real
delivery image. For the disposable gateway startup, environment, migrations
and local TLS use the exact steps in .github/workflows/frontend-ci.yml,
"Registration acceptance over actual gateway and TLS". Test hostname
studgroup.test:8443 maps to loopback; a synthetic key is required.
The normal delivery app stays closed, even with synthetic launch parameters.

In the isolated CI/test environment with the gateway up and synthetic signing
key available, run:

```sh
npx playwright test --config playwright.registration.config.ts --grep-invert "database outage|production build"
```

The browser host generates synthetic Telegram initData; the actual backend
validates HMAC, issues the HttpOnly cookie and persists the approved test
registration steps. No mock successful server responses in this suite.
Video and screenshots are emitted by Playwright and collected in
registration-api-evidence. Actual phone/Telegram keyboard remains a separate
physical-device check. This branch is not production-ready or merged.
