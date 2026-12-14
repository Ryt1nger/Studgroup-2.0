from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from studgroup_api.adapters.telegram_identity import ensure_fresh, verify_init_data
from studgroup_api.domain.registration import (
    SESSION_LIFETIME_SECONDS,
    TEST_CONSENT_VERSION,
    AcademicGroupSelection,
    AuthSession,
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    normalize_display_name,
)
from studgroup_api.domain.registration_store import RegistrationRepository, RegistrationStore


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
    def __init__(self, database: RegistrationStore, signing_key: str) -> None:
        self.database = database
        self.signing_key = signing_key

    def authenticate(
        self, raw: str, consent_version: str, accepted: bool,
        token: str | None, context: str | None,
    ) -> tuple[RegistrationState, str | None]:
        if not accepted or consent_version != TEST_CONSENT_VERSION:
            raise RegistrationError(RegistrationCode.CONSENT_REQUIRED)
        proof = verify_init_data(raw, self.signing_key, utc_now())
        def exchange(repo: RegistrationRepository) -> tuple[RegistrationState, str | None]:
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
                repo.revoke_session(incoming.id, now)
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
            ensure_fresh(proof, utc_now())
            return repo.state(auth), raw_token

        return self.database.run_transaction(exchange)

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

    def require_active_group(
        self, repo: RegistrationRepository, token: str | None, context: str | None
    ) -> tuple[AuthSession, AcademicGroupSelection]:
        """Use inside the same validated transaction as any dependent mutation."""
        auth = self.require_session(repo, token, context)
        selection = repo.get_group_selection(auth.user_id)
        if selection is None:
            raise RegistrationError(RegistrationCode.STEP_CONFLICT)
        return auth, selection

    def state(self, token: str | None, context: str | None) -> RegistrationState:
        if token is None:
            raise RegistrationError(RegistrationCode.INVALID_SESSION)
        return self.database.run_transaction(
            lambda repo: repo.state(self.require_session(repo, token, context))
        )

    def save_profile(self, token: str | None, context: str | None, name: str) -> RegistrationState:
        if token is None:
            raise RegistrationError(RegistrationCode.INVALID_SESSION)

        def save(repo: RegistrationRepository) -> RegistrationState:
            auth = self.require_session(repo, token, context)
            normalized = normalize_display_name(name)
            repo.save_name(auth.user_id, normalized, utc_now())
            return repo.state(auth)

        return self.database.run_transaction(save)

    def revoke(self, token: str | None, context: str | None) -> bool:
        if token is None:
            return False

        def revoke_matching(repo: RegistrationRepository) -> bool:
            auth = repo.find_session(digest_token(token))
            if auth is None:
                return False
            check_context(auth, context, required=True)
            if auth.revoked_at is None:
                repo.revoke_session(auth.id, utc_now())
            # Retain row and proof digest, even after expiry/revocation.
            return True

        return self.database.run_transaction(revoke_matching)
