from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from studgroup_api.adapters.telegram_identity import ensure_fresh, verify_init_data
from studgroup_api.domain.registration import (
    PILOT_CONSENT_VERSION,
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
    def __init__(
        self, database: RegistrationStore, signing_key: str, *,
        consent_version: str | None = TEST_CONSENT_VERSION, allowed_ids: frozenset[int] | None = None,
    ) -> None:
        if (
            consent_version not in {None, TEST_CONSENT_VERSION, PILOT_CONSENT_VERSION}
            or (consent_version is not None and (consent_version == PILOT_CONSENT_VERSION) != (allowed_ids is not None))
            or (allowed_ids is not None and not allowed_ids)
        ):
            raise RegistrationError(RegistrationCode.DISABLED)
        self.database = database
        self.signing_key = signing_key
        self.consent_version = consent_version
        self.allowed_ids = allowed_ids

    def _pilot_owner(self, repo: RegistrationRepository, auth: AuthSession) -> None:
        if self.allowed_ids is not None and repo.identity_telegram_id(auth.user_id) not in self.allowed_ids:
            raise RegistrationError(RegistrationCode.INVALID_SESSION)

    def authenticate(
        self, raw: str, consent_version: str | None, accepted: bool,
        token: str | None, context: str | None,
    ) -> tuple[RegistrationState, str | None]:
        if consent_version != self.consent_version or accepted is not (self.consent_version is not None):
            raise RegistrationError(RegistrationCode.CONSENT_REQUIRED)
        proof = verify_init_data(raw, self.signing_key, utc_now())
        if self.allowed_ids is not None and proof.telegram_user_id not in self.allowed_ids:
            raise RegistrationError(RegistrationCode.INVALID_PROOF)

        def exchange(repo: RegistrationRepository) -> tuple[RegistrationState, str | None]:
            incoming = repo.find_session(digest_token(token))
            # Never operate on a different tab's cookie if it supplied a context.
            check_context(incoming, context, required=False)
            now = utc_now()
            ensure_fresh(proof, now)
            used = repo.find_proof(proof.digest)
            if used is not None:
                if incoming is not None and incoming.id == used.id and is_active(incoming, now):
                    self._pilot_owner(repo, incoming)
                    return repo.state(incoming), None
                raise RegistrationError(RegistrationCode.REPLAY)
            user_id = repo.get_or_create_identity(proof.telegram_user_id, now)
            # New launches have no prior context. They may replace a shared
            # browser cookie, but cannot revoke the unrelated tab's DB session.
            if incoming is not None and context is not None and incoming.revoked_at is None:
                self._pilot_owner(repo, incoming)
                if self.allowed_ids is not None and incoming.user_id != user_id:
                    raise RegistrationError(RegistrationCode.CONTEXT_MISMATCH)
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
        self._pilot_owner(repo, auth)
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
            self._pilot_owner(repo, auth)
            if auth.revoked_at is None:
                repo.revoke_session(auth.id, utc_now())
            # Retain row and proof digest, even after expiry/revocation.
            return True

        return self.database.run_transaction(revoke_matching)
