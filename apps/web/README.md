# StudGroup 2.0 — frontend foundation

Technical foundation only (SG-FE-001). No approved visual design, registration screens, fake authentication, or backend integration.

## Run locally

Node 22.16.0 and npm 10. From the repository root:

```sh
cd apps/web
npm ci
npm run dev
npm run lint
npm run type-check
npm test
npm run build
npx playwright install chromium webkit
npm run test:e2e
```

Set optional public VITE_API_BASE_URL in .env.local using .env.example as reference; default is same-origin /api/. Do not include secrets in Vite variables. Deployment needs SPA history fallback to index.html. No network request is performed on startup. Browser mode is an unauthenticated host, not a Telegram impersonation.

## Structure

- src/app: application composition, shell, routing and generic boundary.
- src/platform: host adapter interface and browser/Telegram implementations. SDK imports stay inside platform/telegram; future native clients can implement their own adapter.
- src/shared/config: validated public configuration.
- src/shared/api: transport and typed decode interface; no domain DTOs or endpoints are invented. The backend owns OpenAPI in packages/contracts; once published, generate types there and provide operation-specific decoders/adapters. Launch proof is kept in memory and will only be transmitted using an approved auth contract. Server verifies identity.
- src/shared/ui: neutral semantic tokens, reusable async states and accessible error recovery. No product style approved.
- tests/e2e: browser smoke across desktop/mobile Chromium and mobile WebKit; simulated offline and viewport bounds.

## Host support and limitations

Telegram SDK initializes only when launch parameters are available; viewport mount is bounded; browser visualViewport is used for the visible area and keyboard occlusion hint. CSS combines Telegram theme and safe-area values with browser fallbacks. Host failures expose a retry; no auth fallback. Real Telegram iOS/Android keyboard and safe-area behavior requires a device test in an approved test bot, not browser emulation. No real data, API auth, registration, native apps or deployment are included.

CI runs only frontend checks in .github/workflows/frontend-ci.yml. All browser tests use the local production build. Architecture baseline: PR #2; synchronize with main before merge.
