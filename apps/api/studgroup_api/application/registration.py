from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as DatabaseTimeout

from studgroup_api.adapters.telegram_identity import ensure_fresh, verify_init_data
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import (
    SESSION_LIFETIME_SECONDS,
    TEST_CONSENT_VERSION,
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    normalize_display_name,
)
from studgroup_api.storage.database import Database
from studgroup_api.storage.registration import RegistrationRepository
from studgroup_api.storage.registration_models import AuthSession


def utc_now() -> datetime:
    return datetime.now(UTC)


def digest_token(token: str | None) -> bytes | None:
    return None if token is None else sha256(token.encode("ascii")).digest()


def check_context(auth: AuthSession | None, context: str | None, required: bool) -> None:
    if context is None and not required:
        return
    try:
        parsed = UUID(context) if context is not None else None
    except (ValueError, AttributeError):
        parsed = None
    if auth is None or parsed != auth.id or context != str(auth.id):
        raise RegistrationError(RegistrationCode.CONTEXT_MISMATCH)


def is_active(auth: AuthSession, now: datetime) -> bool:
    return auth.scope == "registration" and auth.revoked_at is None and auth.expires_at > now


class RegistrationService:
    def __init__(self, database: Database, signing_key: str) -> None:
        self.database = database
        self.signing_key = signing_key

    @contextmanager
    def transaction(self) -> Iterator[RegistrationRepository]:
        try:
            with self.database.transaction() as session:
                yield RegistrationRepository(session)
        except (OperationalError, InterfaceError, DatabaseTimeout):
            raise DependencyUnavailable() from None

    def authenticate(
        self, raw: str, consent_version: str, accepted: bool,
        token: str | None, context: str | None,
    ) -> tuple[RegistrationState, str | None]:
        if not accepted or consent_version != TEST_CONSENT_VERSION:
            raise RegistrationError(RegistrationCode.CONSENT_REQUIRED)
        proof = verify_init_data(raw, self.signing_key, utc_now())
        with self.transaction() as repo:
            repo.lock_identity(proof.telegram_user_id)
            incoming = repo.find_session(digest_token(token))
            # Never operate on a different tab's cookie if it supplied a context.
            check_context(incoming, context, required=False)
            now = utc_now()
            ensure_fresh(proof, now)
            used = repo.find_proof(proof.digest)
            if used is not None:
                if incoming is not None and incoming.id == used.id and is_active(incoming, now):
                    return repo.state(incoming), None
                raise RegistrationError(RegistrationCode.REPLAY)
            user_id = repo.get_or_create_identity(proof.telegram_user_id, now)
            # New launches have no prior context. They may replace a shared
            # browser cookie, but cannot revoke the unrelated tab's DB session.
            if incoming is not None and context is not None and incoming.revoked_at is None:
                incoming.revoked_at = now
            raw_token = token_urlsafe(32)
            auth = AuthSession(
                id=uuid4(), user_id=user_id,
                token_digest=sha256(raw_token.encode("ascii")).digest(),
                proof_digest=proof.digest, proof_valid_until=proof.valid_until,
                scope="registration", created_at=now,
                expires_at=now + timedelta(seconds=SESSION_LIFETIME_SECONDS),
                revoked_at=None,
            )
            repo.add_session(auth)
            return repo.state(auth), raw_token

    def require_session(
        self, repo: RegistrationRepository, token: str | None, context: str | None
    ) -> AuthSession:
        auth = repo.find_session(digest_token(token))
        if auth is None:
            raise RegistrationError(RegistrationCode.INVALID_SESSION)
        check_context(auth, context, required=True)
        if not is_active(auth, utc_now()):
            raise RegistrationError(RegistrationCode.INVALID_SESSION)
        return auth

    def state(self, token: str | None, context: str | None) -> RegistrationState:
        with self.transaction() as repo:
            return repo.state(self.require_session(repo, token, context))

    def save_profile(self, token: str | None, context: str | None, name: str) -> RegistrationState:
        with self.transaction() as repo:
            auth = self.require_session(repo, token, context)
            normalized = normalize_display_name(name)
            repo.save_name(auth.user_id, normalized, utc_now())
            return repo.state(auth)

    def revoke(self, token: str | None, context: str | None) -> bool:
        with self.transaction() as repo:
            auth = repo.find_session(digest_token(token))
            if auth is None:
                return False
            check_context(auth, context, required=True)
            if auth.revoked_at is None:
                auth.revoked_at = utc_now()
            # Retain row and proof digest, even after expiry/revocation.
            return True
