# Agent 01 | SG-FE-006 — visual integration preparation

Status: visual integration authorized by Agent 00. The exact accepted commits
are combined in the dedicated review branch. The preparation notes below
record the pre-integration constraints and decisions.
Common ancestor and initial integration base:
`ba07a77a6a244859e990a3c6e9e617193df1dca8`.
Keep PR #9 Draft. This directory is test-only; never import it from src.

## 1. Frozen, existing shared presentation contract

Source of truth: technically accepted Agent 01 PR #9, commit
`d37d2f1f0ce9a0a206f34e8f767501977b9d85df`.
This is a documentation freeze of existing exports, not a new authorization
contract or a change to the shared components on the integration base.
The agent 00 gate still requires the three explicitly accepted SHAs.

Import from src/features/registration/ui/RegistrationUi.tsx:

- **RegistrationFrame:** children, footer?, intro?, stepKey? (string/number), direction? (forward/back), phase? (enter/exit/idle), interrupted?
- **RegistrationStepTransition:** children, stepKey?, direction?, phase?, interrupted?
- **StudGroupLogo:** no props; original V3 transparent symbol and wordmark
- **StepHeading:** step: number, children
- **RegistrationTextField:** value, onChange, label, placeholder?, disabled?, error?, onFeedback?, clearable?, type? (text/password), autoComplete?, enterKeyHint?
- **NameField:** value, onChange, disabled?, error?, onFeedback?; specialization of RegistrationTextField
- **PrimaryAction:** children, form?, disabled?, busy?, onClick?
- **TextAction:** children, onClick
- **RegistrationStatus:** kind (loading/success/error), children

LivingMatter remains exported by ui/LivingMatter.tsx. Do not copy its
renderer or the source images. Timings are in ui/motion.ts:
icon 50ms, word 440ms, dock 1180ms, ready 1490ms; icon 380ms,
reveal 700ms, dock 520ms, step enter 380ms, exit 160ms.
MotionDirection, MotionPhase and prop types are public. Do not extend
these APIs or revise the timing without coordination.

A stepKey is a presentation identity, never a user/session identifier.
Changing it removes previous content immediately. No deferred old profile,
credentials or success during security-sensitive state changes.
Animation callbacks do not cause server operations or determine readiness.

## 2. Read-only review of drafts; coordination required from Agent 00

At preparation time PR #10 contains AcademicGroupStep and
UniversityAccountStep in registration/academic/AcademicSteps.tsx.
PR #12 contains CompletionView and its controlled CompletionState in
registration/completion/CompletionView.tsx. These observations describe
unaccepted drafts, not selected revisions or stable contracts.

- NameStep and the two academic steps each return their own RegistrationFrame.
  CompletionView also returns a RegistrationFrame. Simply switching between
  component types unmounts the frame and logo. The existing once-per-document
  intro guard prevents replay, but it does not preserve the logo DOM node.
- CompletionView currently has an inner completion-content reg-enter class
  as well as the frame's directional transition. That would stack two
  entry animations. Do not remove classes in a teammate's branch.
- Academic fields include a select, password visibility toggle and separate
  consent controls. These are specialized controls; do not replace them
  with a plain NameField or change consent/security semantics. Completion
  uses a Telegram action with its own icon and the shared primary style.

Proposed composition for Agent 00 approval: retain ONE long-lived
RegistrationFrame with a stable header/StudGroupLogo for the entire visual
review. Each actual step supplies its existing body and footer to that
frame; keep its own local form state and callback contract. Use a single
RegistrationStepTransition keyed by screen within the frame. Use a backward
direction only for actual back intent. Keep the footer's existing form ID
association. Remove the redundant screen-level entry animation only with
the screen owner's agreement. Do not nest an existing whole-step frame in a
second frame. No duplicate implementations, DOM scraping, copied screenshots,
portals or hidden outgoing forms as a workaround.

The concrete slot/composition adaptation is NOT approved yet; it may require
small changes to screens owned by agents 02/03. Agent 00 must authorize
the adaptation in this joint branch or request those agents to supply it.
If accepted components differ, repeat read-only review and escalate.
Do not independently settle overlaps.

## 3. Isolated visual scenario (to connect after SHA gate)

Use a separate test HTML entry and dedicated local-only static build/host,
with an explicit VISUAL DEMO label. No production router, RegistrationApp,
controller, real Telegram SDK, API client, proof, cookie, storage, cloud,
or legal consent submission. No invented backend DTO or HTTP endpoint.
Only approved real React screen exports and callback props. Fixture choices
are ephemeral UI states, not server confirmations.

Proposed review matrix based on current draft screen contracts (reconfirm
names and order against the three accepted revisions):

| Sequence | Actual screen/state to mount        | Review action                                                                |
| -------- | ----------------------------------- | ---------------------------------------------------------------------------- |
| 1        | NameStep                            | Full intro, input/clear, submit, restore/back                                |
| 2        | AcademicGroupStep                   | RANEPA, group, invalid/unavailable, back                                     |
| 3        | UniversityAccountStep               | Local synthetic fields, password reveal, two demo-only labels, error/reentry |
| 4a       | CompletionView install              | Instructions, open/check intent; never open Telegram                         |
| 4b       | CompletionView membership           | Existing-group path; no install action                                       |
| 5        | CompletionView checking/check-error | Living Matter, retry, permissions/not-member/network examples                |
| 6        | CompletionView connected            | Explicit review-only state selection                                         |
| 7        | CompletionView preparing            | Explicit pending/running/done/error task states; no fake percentage          |
| 8        | CompletionView ready                | Explicit review-only ready state, final check mark                           |

For each path, the host selects fixture states only after a visible
test-harness action, never on a background timer that pretends to verify
identity or membership. An explicit review control may advance checking
and preparation; the ready state must not be inferred from animations or
four green tasks. No real credentials: use obviously synthetic strings,
discard password immediately on submission, never retain it in parent state
or emit it to logs/videos as plaintext. Legal labels must clearly say
demonstration; no policy URL or version is invented. App-open intent ends
the demo, not navigation to the product. Review controls must be outside
the product frame and excluded from clean step screenshots.

## 4. Acceptance tests and evidence after gate

- Assert exactly one .reg-screen, .reg-header, .reg-logo, .reg-body,
  and one top-level .reg-step-motion across steps; reject nested frames.
  Retain the actual logo DOM handle and compare node identity at every
  transition (not just equal image pixels). No intro replay on back,
  restore, error, retry, or within either completion path.
- Review forward/back, interrupted/reduced motion, hidden tab, resize
  during intro, rapid transition, failed checks and password re-entry.
  Assert old input and hidden/outgoing profile DOM removed immediately.
  Verify focus moves to the correct step without trapping keyboard input.
- 390x844 V3 reference; 320x568 and 430x932; 320x420 and 390x420
  compressed viewport; synthetic nonzero top/bottom/left/right safe insets.
  Verify no horizontal overflow, controls and focused field scroll into
  the visible area, primary action remains reachable, no overlapping
  header/body/footer, accessible field names/checkboxes and focus ring.
  Verify button/field edges, typography and visual baseline against V3,
  not just screenshot counts. Actual iOS/Android Telegram keyboard/safe
  area requires a separate approved physical-device check.
- Chromium + WebKit visual regressions; mobile Chromium performance with
  DPR3 and 2x CPU throttle, the same accepted budgets: intro >=20 fps,
  p95 frame interval <=80ms; Living Matter >=15 fps and p95 draw callback
  <=65ms. Record actual metrics and capture clean step screenshots and
  uninterrupted videos of both paths, with final SHA, viewport and
  browser metadata. No visual acceptance claim until Agent 00 review.
- Static test host serves only the test build output at an isolated
  loopback origin, no Vite API proxy or backend. Deny network requests
  except known test assets; CSP connect-src 'none', form-action 'none',
  no external navigation. Check no /api/ requests or real Telegram links,
  no cookies/storage writes; scan ordinary production dist and inspect
  build graph to confirm demo entry/assets/markers absent.
- Existing Frontend CI and Staging Delivery remain mandatory; do not
  disable checks or replace prior gateway registration tests.

Prepared helper visual-audit.ts checks shared shell uniqueness, stable logo,
network attempts and visible layout. It deliberately does not render any
placeholder screens or import unaccepted branches.

## 5. Integration authorization and preflight

Wait for Agent 00 to provide exact accepted SHA01, SHA02, SHA03.
Never use a moving branch head or a CI-success label as approval.
Fetch only those commits after authorization; verify ancestry and changed
paths against the pinned common base and inspect cross-agent collisions.

Run from repository root after approved commits are available locally:

```sh
node apps/web/tests/visual-integration/preflight.mjs SHA01 SHA02 SHA03
```

This script only reads Git objects/diffs. It does not fetch, switch, merge,
write refs or authorize itself. A collision, unexpected path or missing
commit blocks integration and requires Agent 00. After coordination, combine
only in frontend/agent-01-registration-visual-integration using non-force
updates, then validate the exact result. Do not merge any PR independently.

## 6. Run the integrated preview

Agent 00 approved the three exact frontend commits and composition adaptation.
The shared RegistrationFrame now supports opt-in composed mode: it owns a
stable header and context, while the actual screen contributes its existing
body/footer via the same frame component. No nested shell or portal. The
completion entry class is no longer duplicated. Optional academic draft
callbacks retain only nonsecret fields in the visual host.

From apps/web with the locked dependencies installed:

```sh
node tests/visual-integration/build-preview.mjs /tmp/StudGroup_Registration_V3.html
SG_VISUAL_HTML=/tmp/StudGroup_Registration_V3.html npx playwright test --config tests/visual-integration/playwright.config.ts
```

Open the HTML directly in a modern browser. All JS, CSS and original PNG
assets are inline. No server, API, storage or CDN required. Choose first,
later or waiting participant in the clearly labeled demo panel before step
3 submission. Use the demo result controls for checking and preparation,
and choose an injected failure to exercise retry. Restart clears memory;
reload replays the intro. Never enter real data. The final screen is only a
visual fixture, not evidence of verified authorization.
