# Agent 00 — RANEPA access checkpoint

Scope: login and public group discovery only. Base 2a6c408f4a63a3e648748b7481c79416e37502dc.
Legacy source 26562ecfa4f9abf7622077d07a855b862ad042c1:
ranepa_browser.py (_sign_in, _open, _state), ranepa_public.py
(discover_public_group, visible_group_identity), ranepa_discovery.py and
ranepa_probe.py. No legacy worker, queue, collector, credential store or
schedule parser imported.

Owner clarification: the official group code submitted on registration step
2 is exactly the search input on https://my.ranepa.ru/schedule/. The adapter
passes it as supplied, validates against the existing canonical code rules,
and returns a source UUID only after the selected page URL and visible
schedule title agree. This UUID is a source reference, not the StudGroup group
ID or an authorization credential. Cache and persistence are Agent 04's
responsibility; revalidate before a future fetch. Ambiguous results fail closed.

Internal async interface in adapters/ranepa_access.py:
- discover_public_group(page, code) -> PublicGroupResult.
- login_cabinet(page, login, password) -> CabinetStatus.
- inspect_cabinet(page) -> CabinetStatus, including after an authorized
  interactive challenge is resolved.

The browser page is supplied by the future isolated browser lifecycle owner;
the functions use ordinary Playwright-compatible methods. No new dependency
or browser installation is included in this checkpoint. The caller must
enforce separate contexts for public and per-user access, close them on
revocation/expiry, retrieve credentials from the existing broker only after
consent and generation checks, never serialize them or storage_state to logs,
and fence downstream writes against account/selection revision. The adapter
must not be called from a retryable database transaction.

SESSION_VISIBLE means only a positive observed cabinet UI, not verified account
ownership, academic enrollment, or product access. A future explicit verifier
must prove those before bootstrap completion. The login entry remains the
legacy observed cabinet URL, but no timetable data is parsed. Additional
access checks return ACTION_REQUIRED; no automatic circumvention, no forced
click, no solving service or paid calls. An approved interactive/official
challenge flow may continue on the same isolated page.

No queue wiring, DB/API changes, external calls, live login, actual data
retrieval or real credentials in this PR. Selectors are legacy observations,
not verified against a current live authenticated page. Offline tests cover
identity matching, standard form submission and fail-closed challenge/origin.
Before live use, confirm official authorized access, browser dependency/runtime,
current group code format and exact UI identity markers.
