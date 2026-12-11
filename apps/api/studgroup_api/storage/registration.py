from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from studgroup_api.domain.registration import (
    TEST_CONSENT_VERSION,
    RegistrationState,
    RegistrationStep,
)
from studgroup_api.storage.registration_models import (
    AuthSession,
    RegistrationProgress,
    TelegramAccount,
    User,
)


class RegistrationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def lock_identity(self, telegram_id: int) -> None:
        # One transaction-scoped lock per verified Telegram identity across API processes.
        self.db.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:identity AS bigint))"),
            {"identity": telegram_id},
        )

    def find_session(self, token_digest: bytes | None) -> AuthSession | None:
        if token_digest is None:
            return None
        return self.db.scalar(
            select(AuthSession)
            .where(AuthSession.token_digest == token_digest)
            .with_for_update()
        )

    def find_proof(self, digest: bytes) -> AuthSession | None:
        return self.db.scalar(select(AuthSession).where(AuthSession.proof_digest == digest))

    def get_or_create_identity(self, telegram_id: int, now: datetime) -> UUID:
        account = self.db.get(TelegramAccount, telegram_id)
        if account is not None:
            return account.user_id
        user_id = uuid4()
        self.db.add(User(id=user_id, display_name=None, created_at=now, updated_at=now))
        self.db.flush()
        self.db.add(
            TelegramAccount(telegram_user_id=telegram_id, user_id=user_id, created_at=now)
        )
        self.db.add(RegistrationProgress(
            user_id=user_id, next_step=RegistrationStep.DISPLAY_NAME.value,
            test_consent_version=TEST_CONSENT_VERSION, test_consent_at=now,
            created_at=now, updated_at=now,
        ))
        self.db.flush()
        return user_id

    def add_session(self, auth: AuthSession) -> None:
        self.db.add(auth)
        self.db.flush()

    def state(self, auth: AuthSession) -> RegistrationState:
        row = self.db.execute(
            select(User, RegistrationProgress)
            .join(RegistrationProgress, RegistrationProgress.user_id == User.id)
            .where(User.id == auth.user_id)
        ).one()
        user, progress = row
        return RegistrationState(
            user.id, auth.id, user.display_name,
            RegistrationStep(progress.next_step), auth.expires_at,
        )

    def save_name(self, user_id: UUID, name: str, now: datetime) -> None:
        # Distinct active sessions for the same person serialize profile changes.
        user = self.db.scalar(select(User).where(User.id == user_id).with_for_update())
        progress = self.db.get(RegistrationProgress, user_id)
        if user is None or progress is None:
            raise RuntimeError("Registration invariant violated")
        if user.display_name != name or progress.next_step != RegistrationStep.ACADEMIC_GROUP:
            user.display_name = name
            user.updated_at = now
            progress.next_step = RegistrationStep.ACADEMIC_GROUP.value
            progress.updated_at = now
            self.db.flush()
