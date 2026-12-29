"""Isolated LK credential domain. No HTTP, YDB, or external LK dependencies."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from unicodedata import category
from uuid import UUID

MAX_REVISION = (1 << 53) - 1


class AccountError(Exception):
    """Fixed public-safe code; never attach input data."""


class Purpose(StrEnum):
    STORAGE = "university_account_storage"
    ACCESS = "university_account_access"


class ConsentStatus(StrEnum):
    REQUIRED = "required"
    ACCEPTED = "accepted"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True)
class Document:
    purpose: Purpose
    version: str
    text: str

    @property
    def digest(self) -> str:
        return sha256(self.text.encode("utf-8")).hexdigest()


# Synthetic only: these are fixtures, not legal documents.
DOCUMENTS = (
    Document(Purpose.STORAGE, "lk-storage-test-v1",
             "SYNTHETIC TEST ONLY: allow storage and processing of synthetic LK credentials."),
    Document(Purpose.ACCESS, "lk-access-test-v1",
             "SYNTHETIC TEST ONLY: allow future access to a synthetic university account."),
)


@dataclass(frozen=True)
class ConsentInput:
    purpose: Purpose
    version: str
    document_sha256: str
    accepted: bool


CLIENT_DOCUMENTS = (
    Document(Purpose.STORAGE, "lk-storage-v1",
             "Разрешаю StudGroup хранить мои логин и пароль от ЛК РАНХиГС в зашифрованном виде "
             "для синхронизации учебных данных до отключения личного кабинета."),
    Document(Purpose.ACCESS, "lk-access-v1",
             "Разрешаю StudGroup входить в мой ЛК РАНХиГС и получать сведения о группе, "
             "расписании, посещаемости и успеваемости для работы приложения."),
)


def validate_consents(inputs: tuple[ConsentInput, ...], documents: tuple[Document, ...] = DOCUMENTS) -> None:
    if len(inputs) != len(documents):
        raise AccountError("university_consent_required")
    for doc in documents:
        matches = [item for item in inputs if item.purpose == doc.purpose]
        if len(matches) != 1:
            raise AccountError("university_consent_required")
        item = matches[0]
        if (item.accepted is not True or item.version != doc.version
                or item.document_sha256 != doc.digest):
            raise AccountError("university_consent_required")


@dataclass(frozen=True, repr=False)
class Credentials:
    login: str
    password: str

    def validate(self) -> None:
        if type(self.login) is not str or type(self.password) is not str:
            raise AccountError("validation_error")
        try:
            login_size = len(self.login.encode("utf-8"))
            password_size = len(self.password.encode("utf-8"))
        except UnicodeError:
            raise AccountError("validation_error") from None
        if (not 1 <= login_size <= 256 or not 1 <= password_size <= 1024
                or self.login != self.login.strip()
                or any(category(c)[0] == "C" or category(c) in {"Zl", "Zp"}
                       for c in self.login)
                or "\x00" in self.password):
            raise AccountError("validation_error")


@dataclass(frozen=True, repr=False)
class SessionProof:
    token: str | None
    context_id: UUID | str | None


@dataclass(frozen=True)
class AuthorizedContext:
    """Only supplied by the existing authenticated transaction adapter."""

    user_id: UUID
    institution_id: str
    session_id: UUID
    group_id: UUID | None = None
    selection_version: int = 1


@dataclass(frozen=True)
class ConsentEvent:
    event_id: UUID
    user_id: UUID
    institution_id: str
    session_id: UUID
    purpose: Purpose
    version: str
    document_sha256: str
    event_type: str
    recorded_at: datetime
    operation_id: UUID
    related_acceptance_id: UUID | None = None
    synthetic: bool = True


@dataclass(frozen=True)
class ConsentSlot:
    status: ConsentStatus = ConsentStatus.REQUIRED
    acceptance: ConsentEvent | None = None

    def __post_init__(self) -> None:
        if (self.status == ConsentStatus.ACCEPTED) != (self.acceptance is not None):
            raise AccountError("account_invariant")


@dataclass(frozen=True)
class AccountState:
    revision: int = 0
    saved: bool = False
    verified_revision: int | None = None
    storage: ConsentSlot = field(default_factory=ConsentSlot)
    access: ConsentSlot = field(default_factory=ConsentSlot)

    def __post_init__(self) -> None:
        validate_revision(self.revision)
        if self.saved and (self.revision == 0 or self.storage.acceptance is None
                           or self.access.acceptance is None):
            raise AccountError("account_invariant")
        if not self.saved and (self.storage.acceptance is not None
                               or self.access.acceptance is not None):
            raise AccountError("account_invariant")
        for purpose, slot in ((Purpose.STORAGE, self.storage), (Purpose.ACCESS, self.access)):
            if slot.acceptance is not None and (
                slot.acceptance.purpose != purpose or slot.acceptance.event_type != "accepted"
                or type(slot.acceptance.synthetic) is not bool
            ):
                raise AccountError("account_invariant")
        if self.verified_revision is not None and (
            not self.saved or self.verified_revision != self.revision
        ):
            raise AccountError("account_invariant")


@dataclass(frozen=True)
class AccountView:
    credentials_status: str
    verification_status: str
    revision: int
    storage_consent_status: ConsentStatus
    access_consent_status: ConsentStatus


def current_consent(slot: ConsentSlot, doc: Document) -> ConsentStatus:
    acceptance = slot.acceptance
    if acceptance is None:
        return slot.status
    if acceptance.version != doc.version or acceptance.document_sha256 != doc.digest:
        return ConsentStatus.REQUIRED
    return ConsentStatus.ACCEPTED


def validate_owner(state: AccountState, context: AuthorizedContext) -> None:
    for slot in (state.storage, state.access):
        acceptance = slot.acceptance
        if acceptance is not None and (
            acceptance.user_id != context.user_id
            or acceptance.institution_id != context.institution_id
        ):
            raise AccountError("account_invariant")


def view(state: AccountState) -> AccountView:
    docs = CLIENT_DOCUMENTS if state.storage.acceptance and not state.storage.acceptance.synthetic else DOCUMENTS
    storage = current_consent(state.storage, docs[0])
    access = current_consent(state.access, docs[1])
    verified = (
        state.verified_revision is not None
        and storage == access == ConsentStatus.ACCEPTED
    )
    return AccountView(
        "saved" if state.saved else "not_saved",
        "verified" if verified else "not_verified",
        state.revision, storage, access,
    )


def validate_revision(revision: int) -> None:
    if type(revision) is not int or not 0 <= revision <= MAX_REVISION:
        raise AccountError("validation_error")


def next_revision(revision: int) -> int:
    validate_revision(revision)
    if revision == MAX_REVISION:
        raise AccountError("revision_exhausted")
    return revision + 1


@dataclass(frozen=True)
class Operation:
    operation_id: UUID
    action: str
    expected_revision: int
    applied_revision: int


def check_operation(operation: Operation | None, action: str, expected: int) -> bool:
    if operation is None:
        return False
    if operation.action != action or operation.expected_revision != expected:
        raise AccountError("operation_id_conflict")
    return True


def check_revision(state: AccountState, expected: int) -> None:
    if state.revision != expected:
        raise AccountError("university_account_revision_conflict")
