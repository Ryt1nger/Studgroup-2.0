# StudGroup 2.0 — frontend foundation

Technical foundation SG-FE-001/001.1. No product screens, approved design, registration or fake authentication.

## Local development

Node 22.16.0 and npm 10. From the repository root, start the isolated backend using docs/BACKEND_FOUNDATION.md. Then:

```sh
cd apps/web
npm ci
npm run contracts:check
npm run dev
npm run format:check
npm run lint
npm run type-check
npm test
npm run build
npx playwright install chromium webkit
npm run test:e2e
npm run test:integration -- --grep "healthy backend"
```

All browser API calls use same-origin /api/. Vite dev and preview proxy strip /api and forward to http://127.0.0.1:8000 by default. Change the local loopback target only with server-side SG_API_PROXY_TARGET (see .env.example). Production must configure its reverse proxy for /api/ before SPA fallback, preserving status and X-Request-ID; no production deployment is part of this PR. No API call is made on startup. Browser mode does not authenticate or impersonate Telegram.

## API contracts

The backend owns packages/contracts/openapi.json. Run npm run contracts:generate after an approved contract change; commit generated.ts. npm run contracts:check compares exact deterministic generator output and fails on drift. Contract generation and CI use only the shared contract in this checkout; synchronize with main before working on contract-dependent changes. API operation wrappers use generated types plus runtime decoders. HTTP errors preserve validated error.code, error.message, error.request_id and the correlation header; malformed envelopes are not exposed. Network, offline, cancellation and invalid response remain distinct. No automatic retry of mutations.

## Structure

- src/app: composition, shell, routing and generic boundary; no demo screens.
- src/platform: host adapter interface and browser/Telegram implementations. SDK imports stay inside platform/telegram; future native clients may provide their own adapter.
- src/shared/config: same-origin API base.
- src/shared/api: transport, generated OpenAPI types and health/readiness operation adapters.
- src/shared/ui: neutral semantic tokens, reusable async states and accessible error recovery.
- tests/e2e: browser smoke against production build.
- tests/integration: actual frontend transport via Vite proxy to isolated backend; offline/reconnect, 404, 503 and test-only 500 injection. CI stops/restarts only its disposable database and uses an isolated second API instance for fault injection; no added production route.

## Telegram lifecycle and limits

Launch parameters establish the host, not identity. Launch proof stays in memory; no transmission until an approved auth contract exists. SDK initialization and partial-failure cleanup are isolated; pagehide (except bfcache) and Vite HMR dispose the app. SDK 3.3.0 has bounded viewport mount, but no public viewport.unmount in installed types; late completion cannot bind CSS after disposal. Browser visualViewport is used for visible height. Real Telegram iOS/Android keyboard, safe-area and native behavior need a device check in an approved test bot. No live external integration, native apps or deployment included.

CI runs on frontend, backend and shared contract changes and validates the backend export, generated types, lint/type-check, unit tests, production build and actual API integration.

## SG-FE-002 — Registration UI foundation (pre-contract)

The name screen and Living Matter are presentation components under src/features/registration. The canvas is a port of the approved 3600-particle HTML algorithm. The wordmark is a vector reconstruction from the recovered reference image; exact font and source assets still need verification against the full ZIP. No new API DTOs or endpoints are declared.

Production routing is intentionally unchanged until the backend publishes the registration contract and architecture confirms the consent order. The test-only Vite fixture exercises the name, restored view, loading, errors, success and Canvas; it is not authentication or persistence. It is never imported by the production application. Run `npm run test:integration -- --grep "Registration UI"` to exercise it. CI stores screenshots as test artifacts.

After contract approval: wire the existing platform launch proof to backend, resume server state, and save name using generated OpenAPI types. Never treat a local UI state as server confirmation. No personal data is persisted by this implementation.

Registration identity integration follows PR #5 and its approved refinements:
same-origin HTTPS, server-owned HttpOnly Secure cookie, server-validated
session context, no token or profile persistence in browser storage. The UI
receives only a confirmed presentation state and a nonsecret render epoch.
A context switch or auth failure must discard previous inputs immediately,
cancel pending requests and reject late results. Do not mount the name view
from a previous cookie before the current launch is verified. The UI tests
exercise local view reset only; actual session isolation and stale-response
handling require the final backend contract and real integration tests.

## SG-FE-002.1 / 002.2 — isolated gateway acceptance

The main Telegram route is fail-closed in production until real legal consent
is approved. The separate registration-test Vite config compiles only the
test host fixture to an external temporary directory; normal Vite config
rejects that mode. The production build excludes the synthetic registration
composition and is scanned by node scripts/check-production.mjs dist.
No browser query parameter or storage flag enables it.

The controller keeps the confirmed session context and unsaved name draft in
instance memory only. Revalidation hides the form while checking GET; only
a matching user/context can recover the draft. Successful save, expiry,
invalid context, logout and disposal clear it. A logout attempt removes the
profile immediately; on failure, retain only the context for an explicit
DELETE retry, never auto-restore the old profile or retry a mutation.

CI reads the immutable gateway and Dockerfile from PR #7 SHA
6de12d192c5b0161e1cd8308b2033a7a4742af19 into a temporary build context
without changing that branch or the gateway source. It builds the actual
delivery image and tests production assets, then runs the same image with
a separate read-only test asset mount at /app/web. Uvicorn serves TLS at
https://studgroup.test:8443, with the original /api Mount, a disposable
certificate, a synthetic signing key and isolated PostgreSQL. Playwright
maps the hostname to loopback and accepts the ephemeral certificate only
in its test context. Backend issues the genuine HttpOnly Secure cookie.
The production and test asset builds are separate; no test asset is copied
into the delivery image. The test gate is enabled only on disposable CI.
Screenshots/videos use synthetic names only. No live deployment.

Living Matter retains the approved 3600-particle algorithm. CI measures
draw callback time and actual rendered frame cadence at a 390x844 mobile
viewport, DPR 3 (Canvas capped at 2), 2x Chromium CPU throttling, with
a 15 fps minimum and 65 ms p95 callback budget. This is a reproducible
runner regression check, not a physical mobile device benchmark.
