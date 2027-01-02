"""Login-only consumer for the private pilot. No data or enrollment receipts."""
import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Any
from uuid import uuid4

from playwright.async_api import Route, async_playwright

from studgroup_api.adapters.admin_diagnostics import Code, job_run, personal_run, publish
from studgroup_api.adapters.ranepa_access import HOST, trusted_origin
from studgroup_api.adapters.ranepa_registration import check_login
from studgroup_api.adapters.university_account_crypto import (
    Envelope,
    EnvelopeCipher,
    WrappedKey,
    binding,
)
from studgroup_api.application.lease_guard import lease_guard
from studgroup_api.domain.bootstrap import (
    MAX_ATTEMPTS,
    BootstrapFailure,
    PersonalLease,
    PersonalTask,
)
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.university_account import AccountError, AuthorizedContext
from studgroup_api.manual.ranepa_manual_captcha import ManualBridge
from studgroup_api.storage.bootstrap_ydb import PersonalQueue, current_task, update_job, validated
from studgroup_api.storage.ydb_repository import Row, YdbRepository, timestamp

SESSIONS = "lk_browser_sessions"


@dataclass(frozen=True, repr=False)
class Access:
    context: AuthorizedContext
    envelope: Envelope
    revision: int
    storage_id: str
    access_id: str
    saved: Row | None

    def scope(self, expiry: datetime, environment: str) -> bytes:
        return binding(self.context, self.revision, environment) + json.dumps(
            [self.storage_id, self.access_id, expiry.astimezone(UTC).isoformat()]
        ).encode()


def authorize(repo: YdbRepository, task: PersonalTask, allowed: frozenset[int]) -> Access:
    if (not repo.lk_worker or repo.consent_version is not None
            or current_task(repo, task.user_id) != task
            or repo.identity_telegram_id(task.user_id) not in allowed):
        raise BootstrapFailure("authorization_changed", retryable=False)
    account = repo.university_account_state(task.user_id, task.institution_id)
    storage, access = account.storage.acceptance, account.access.acceptance
    if (not storage or not access or storage.synthetic or access.synthetic
            or storage.user_id != task.user_id or access.user_id != task.user_id
            or storage.event_id == access.event_id):
        raise BootstrapFailure("authorization_changed", retryable=False)
    context = AuthorizedContext(task.user_id, task.institution_id, access.session_id,
                                task.group_id, task.selection_version)
    return Access(context, repo.university_account_envelope(context, task.account_revision),
                  task.account_revision, str(storage.event_id), str(access.event_id),
                  repo.one(SESSIONS, str(task.user_id)))


def cookie_state(state: Any) -> dict[str, Any]:
    # Only the portal's cookies. Do not copy page content, local storage or form data.
    if not isinstance(state, dict) or not isinstance(state.get("origins"), list) or not isinstance(state.get("cookies"), list):
        raise ValueError("invalid_session")
    cookies = [c for c in state["cookies"] if isinstance(c, dict) and
               c.get("domain") in {HOST, "." + HOST, ".ranepa.ru"} and c.get("name") and c.get("value")]
    if not cookies:
        raise ValueError("missing_session")
    return {"cookies": cookies, "origins": []}


def restored_storage_state(access: Access, cipher: EnvelopeCipher) -> dict[str, Any] | None:
    """Adapted from StudGroup's ranepa_worker, with consent-bound envelopes."""
    row = access.saved
    if not row:
        return None
    try:
        expiry = timestamp(row["expires_at"])
        if (expiry <= datetime.now(UTC) or row["account_revision"] != access.revision
                or row["selection_revision"] != access.context.selection_version
                or row["user_id"] != str(access.context.user_id)
                or row["storage_event_id"] != access.storage_id or row["access_event_id"] != access.access_id):
            return None
        envelope = Envelope(row["nonce"], row["ciphertext"], WrappedKey(
            row["kek_id"], row["kek_version"], row["wrapped_nonce"], row["wrapped_dek"]))
        return cookie_state(json.loads(cipher.open_session(envelope, access.scope(expiry, cipher.environment))))
    except (AccountError, KeyError, ValueError, TypeError, RuntimeError):
        return None


async def restrict(route: Route) -> None:
    if trusted_origin(route.request.url):
        await route.continue_()
    else:
        await route.abort()


# The free staging service has one small memory budget. Jobs remain leased
# and independent, but only one Chromium process is admitted at a time.
_BROWSER_SLOT = BoundedSemaphore(1)


@asynccontextmanager
async def isolated_page(state: Any) -> AsyncIterator[Any]:
    while not _BROWSER_SLOT.acquire(blocking=False):
        await asyncio.sleep(0.25)
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                context = await browser.new_context(
                    locale="ru-RU", timezone_id="Europe/Moscow", accept_downloads=False,
                    service_workers="block", viewport={"width": 1280, "height": 960}, storage_state=state,
                )
                await context.route("**/*", restrict)
                context.set_default_timeout(8000)
                yield await context.new_page()
            finally:
                await browser.close()
    finally:
        _BROWSER_SLOT.release()


class LoginWorker:
    def __init__(self, queue: PersonalQueue, cipher: EnvelopeCipher, allowed: frozenset[int], bridge: ManualBridge):
        self.queue = queue
        self.cipher = cipher
        self.allowed = allowed
        self.bridge = bridge
        self._cleanup = Lock()
        self._next_cleanup = 0.0

    def cleanup(self) -> None:
        # Never grant a stale session, even between physical cleanup passes.
        with self._cleanup:
            if monotonic() < self._next_cleanup:
                return

            def purge(repo: YdbRepository) -> None:
                if not repo.lk_worker or repo.consent_version is not None:
                    return
                decl, params = repo.parameters(SESSIONS, {"expires_at": datetime.now(UTC)})
                expired = repo.rows(f"{decl} SELECT user_id FROM {SESSIONS} "
                                    "WHERE expires_at <= $expires_at LIMIT 8;", params)
                for row in expired:
                    uid = row["user_id"]
                    decl, params = repo.parameters(SESSIONS, {"user_id": uid})
                    repo.rows(f"{decl} DELETE FROM {SESSIONS} WHERE user_id=$user_id;", params)
                    job = repo.one("personal_bootstrap_jobs", uid)
                    if job and job["status"] == "queued" and not job["data_revision"]:
                        repo.rows(f"{decl} UPDATE university_account_state SET verified_revision=NULL "
                                  "WHERE user_id=$user_id;", params)

            validated(self.queue.store, purge)
            self._next_cleanup = monotonic() + 60

    def login(self, lease: PersonalLease) -> bool:
        task = lease.task
        access = validated(self.queue.store, lambda repo: authorize(repo, task, self.allowed))
        credentials = self.cipher.open(access.envelope, access.context, access.revision)
        state = restored_storage_state(access, self.cipher)
        snapshot: list[tuple[datetime, Envelope, bool]] = []

        async def verified(page: Any, reused: bool) -> None:
            now = datetime.now(UTC)
            payload = json.dumps(cookie_state(await page.context.storage_state()), separators=(",", ":")).encode()
            scope = access.scope(now + timedelta(hours=24), self.cipher.environment)
            snapshot.append((now, self.cipher.seal_session(payload, scope), reused))

        with lease_guard(lambda waiting: self.queue.renew(lease, waiting)):
            check_login(lambda: isolated_page(state), credentials,
                        manual=self.bridge.offer_manual_captcha, verified=verified,
                        restored=state is not None, leased=True)
        if len(snapshot) != 1 or not self.queue.persisting(lease):
            raise BootstrapFailure("authorization_changed", retryable=False)
        instant, envelope, restored = snapshot[0]

        def finish(repo: YdbRepository) -> None:
            now = datetime.now(UTC)
            if (not self.queue._owns(repo, lease, now) or
                    authorize(repo, task, self.allowed) != access):
                raise BootstrapFailure("authorization_changed", retryable=False)
            key = envelope.wrapped_key
            values: Row = {
                "user_id": str(task.user_id), "account_revision": task.account_revision,
                "selection_revision": task.selection_version, "storage_event_id": access.storage_id,
                "access_event_id": access.access_id, "verified_at": instant,
                "expires_at": instant + timedelta(hours=24), "kek_id": key.key_id,
                "kek_version": key.key_version, "wrapped_nonce": key.nonce, "wrapped_dek": key.ciphertext,
                "nonce": envelope.nonce, "ciphertext": envelope.ciphertext,
            }
            decl, params = repo.parameters(SESSIONS, values)
            fields = ", ".join(values)
            args = ", ".join("$" + name for name in values)
            repo.rows(f"{decl} UPSERT INTO {SESSIONS} ({fields}) VALUES ({args});", params)
            decl, params = repo.parameters("university_account_state", {
                "user_id": str(task.user_id), "verified_revision": task.account_revision,
            })
            repo.rows(f"{decl} UPDATE university_account_state SET verified_revision=$verified_revision "
                      "WHERE user_id=$user_id;", params)
            # Leave collection queued. Auth is neither enrollment nor a completed bootstrap.
            update_job(repo, task.user_id, status="queued", stage="waiting", attempts=lease.attempts - 1,
                       verification_revision=uuid4().hex, data_revision="", enrollment_revision="",
                       lease_token="", error_code="", available_at=now, lease_until=now, updated_at=now)

        validated(self.queue.store, finish)
        return restored

    def run_once(self) -> bool:
        self.cleanup()
        lease = self.queue.claim(login_ids=self.allowed)
        if lease is None:
            return False
        task = lease.task
        started = monotonic()
        with job_run(personal_run(task.user_id, task.account_revision, task.selection_version)):
            publish(Code.LK_JOB_STARTED, count=lease.attempts)
            try:
                reused = self.login(lease)
            except RegistrationError as exc:
                if exc.code == RegistrationCode.LK_REJECTED:
                    failure = BootstrapFailure("credentials_rejected", retryable=False)
                elif exc.code == RegistrationCode.LK_ACTION:
                    failure = BootstrapFailure("captcha_unavailable")
                else:
                    failure = BootstrapFailure("source_unavailable")
            except BootstrapFailure as error:
                failure = error
            except AccountError:
                failure = BootstrapFailure("authorization_changed", retryable=False)
            except Exception:
                failure = BootstrapFailure("source_unavailable")
            else:
                if reused:
                    publish(Code.LK_SESSION_RESTORED)
                publish(Code.LK_AUTH_SUCCESS, count=lease.attempts, duration_ms=int((monotonic()-started)*1000))
                return True
            if not self.queue.fail(lease, failure.code, failure.retryable):
                publish(Code.LK_LEASE_LOST, count=lease.attempts)
                return True
            if failure.code == "credentials_rejected":
                publish(Code.LK_LOGIN_REJECTED)
            if failure.code == "timeout":
                publish(Code.JOB_TIMEOUT)
            retry = failure.retryable and lease.attempts < MAX_ATTEMPTS
            publish(Code.LK_RETRY_WAIT if retry else Code.LK_AUTH_FAILED, count=lease.attempts,
                    duration_ms=int((monotonic()-started)*1000), error_kind=failure.code)
            return True
