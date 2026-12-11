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

## SG-FE-002.1 — live API integration in isolated test mode

The main Telegram route now mounts RegistrationApp. Ordinary production/local
builds fail closed: no initData/profile exchange until real legal consent is
approved. The separate Vite mode registration-test requires HTTPS
registration.test:5443 and an explicit synthetic consent action. The test
host fixture imports the real app and SDK; it never implements authentication.
The Node test signer generates synthetic proofs, the browser receives only
the signed proof. Browser cookies are issued by real FastAPI on isolated
PostgreSQL; the frontend never reads them. Context UUID is instance memory
only; GET/PUT/DELETE carry X-Registration-Session-ID. A new launch always
POSTs proof and confirms GET before displaying state. 401/409, invalid
responses and expiry discard local state; no logout for another context.
Responses from aborted/disposed requests are ignored. Mutations are never
automatically retried; reconnect/foreground revalidates with GET.
The name completion view is only reached after server confirmation.
No academic-group screen or real consent flow is implemented.

CI generates a disposable TLS certificate and synthetic signer, starts
a local FastAPI test process with the approved backend settings, exercises
actual requests via the HTTPS Vite proxy (loopback only), and stops the
disposable DB for the 503 check. Run playwright.registration.config.ts
only with this isolated setup. This equivalent harness is not a deployment
or a physical Telegram WebView test. Screenshots/videos contain synthetic
data only and are stored as registration-api-evidence.
