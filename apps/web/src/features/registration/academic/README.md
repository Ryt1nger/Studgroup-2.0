# SG-FE-004 — academic registration screens

Agent 02. Presentation-only components. Reuse the shared registration frame,
heading, fields CSS and primary action. Agent 01 owns motion and common UI.

- Step 2 follows the accepted V3 prototype; only RANEPA is selectable.
  The view checks nonempty input; no invented group-code format, normalization,
  institutional ID or lookup logic.
- Step 3 follows mockup 03. Both legal labels are required props; the fixture
  uses explicitly nonlegal copy. The final content, document versions and
  legal details callbacks require approval. The fixture labels both consents
  explicitly as synthetic and tests that neither consent implies the other.
- Credentials are transient form state, cleared on every submission and
  unmount. Retry requires reentry of the password. Never persist or log them.
  The host must remount on session/account changes and must not cache credentials.
- No positive verification state in the component. A save is not verification.
- Optional `frameProps` is inferred from the existing `RegistrationFrame` type.
  The host can supply agent 01 motion parameters when its shared UI lands;
  neither step owns animation timing or invents a second motion system.
- No API or controller changes. The view props express local user intent only;
  agents 04 and 05 must approve the actual transport contract before integration.

## Test-only evidence

Run from apps/web:

```sh
npm run test:integration -- --grep "Registration UI: academic|Registration UI: university"
```

The existing CI's Registration UI filter includes these isolated component
scenarios. PNG and WebM files are generated under test-results and collected
by the existing registration-ui-evidence artifact. No real data or network
requests are needed for this fixture.
