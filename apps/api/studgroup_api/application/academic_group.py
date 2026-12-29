"""Step 2 orchestration: YDB admission -> PG commit -> YDB selection."""

from dataclasses import replace
from time import monotonic
from typing import Protocol

from studgroup_api.adapters.university_account_crypto import Envelope, EnvelopeCipher
from studgroup_api.application.registration import RegistrationService, utc_now
from studgroup_api.domain.academic_group import (
    Institution,
    normalize_group_code,
    valid_institution_id,
)
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import (
    AcademicGroup,
    AcademicGroupSelection,
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    RegistrationStep,
)
from studgroup_api.domain.registration_store import RegistrationRepository, SelectionRebind
from studgroup_api.domain.university_account import AccountError, AuthorizedContext, next_revision

REQUEST_BUDGET = 8.0


class GroupCatalog(Protocol):
    def institutions(self, *, deadline: float) -> tuple[Institution, ...]: ...
    def resolve(self, institution_id: str, code: str, *, deadline: float) -> AcademicGroup: ...


class AcademicGroupService:
    def __init__(self, registration: RegistrationService, catalog: GroupCatalog,
                 cipher: EnvelopeCipher | None = None) -> None:
        self.cipher = cipher
        self.registration = registration
        self.catalog = catalog

    def institutions(self, token: str | None, context: str | None) -> tuple[Institution, ...]:
        deadline = monotonic() + REQUEST_BUDGET
        if token is None:
            raise RegistrationError(RegistrationCode.INVALID_SESSION)

        def admit(repo: RegistrationRepository) -> None:
            self.registration.require_session(repo, token, context)

        self.registration.database.run_transaction(admit, deadline=deadline)
        return self.catalog.institutions(deadline=deadline)

    def save(
        self, token: str | None, context: str | None, institution_id: str, group_code: str
    ) -> RegistrationState:
        deadline = monotonic() + REQUEST_BUDGET
        if token is None:
            raise RegistrationError(RegistrationCode.INVALID_SESSION)

        def admission(repo: RegistrationRepository) -> tuple[
            str, RegistrationState | None, AcademicGroupSelection | None,
            tuple[AuthorizedContext, int, Envelope] | None,
        ]:
            auth = self.registration.require_session(repo, token, context)
            state = repo.state(auth)
            if not valid_institution_id(institution_id):
                raise RegistrationError(RegistrationCode.INSTITUTION_NOT_SUPPORTED)
            code = normalize_group_code(group_code)
            if state.academic_group is not None:
                if (state.academic_group.institution_id, state.academic_group.group_code) == (institution_id, code):
                    return code, state, None, None
                if (self.registration.consent_version is not None or state.registration_complete
                        or state.next_step not in {RegistrationStep.UNIVERSITY_ACCOUNT, RegistrationStep.BOT_CONNECTION}
                        or state.academic_group.institution_id != institution_id):
                    raise RegistrationError(RegistrationCode.STEP_CONFLICT)
                selection = repo.get_group_selection(auth.user_id)
                if selection is None:
                    raise RegistrationError(RegistrationCode.STEP_CONFLICT)
                account = repo.university_account_state(auth.user_id, institution_id)
                if not account.saved:
                    return code, None, selection, None
                owner = AuthorizedContext(auth.user_id, institution_id, auth.id, selection.group.id, selection.version)
                secret = repo.university_account_envelope(owner, account.revision)
                return code, None, selection, (owner, account.revision, secret)
            if state.next_step != RegistrationStep.ACADEMIC_GROUP or state.display_name is None:
                raise RegistrationError(RegistrationCode.STEP_CONFLICT)
            return code, None, None, None

        code, prior, expected, saved = self.registration.database.run_transaction(admission, deadline=deadline)
        if prior is not None:
            return prior
        group = self.catalog.resolve(institution_id, code, deadline=deadline)
        if (group.institution_id, group.group_code) != (institution_id, code):
            raise RuntimeError("Catalog returned unexpected key")
        rebind = None
        if saved is not None:
            # Crypto runs outside the retryable callback. The transaction below
            # compares the original envelope and account revision before writing.
            if self.cipher is None:
                raise DependencyUnavailable()
            owner, revision, original = saved
            target = replace(owner, group_id=group.id, selection_version=next_revision(owner.selection_version))
            try:
                replacement = self.cipher.seal(self.cipher.open(original, owner, revision), target, revision)
            except AccountError:
                raise DependencyUnavailable() from None
            rebind = SelectionRebind(owner, revision, original, replacement)
        if monotonic() >= deadline:
            raise DependencyUnavailable()

        def confirm(repo: RegistrationRepository) -> RegistrationState:
            # Recheck authorization after independent PG commit. Only YDB retries this callback.
            auth = self.registration.require_session(repo, token, context)
            if expected is None:
                repo.confirm_group_selection(auth.user_id, group, utc_now())
            else:
                repo.replace_group_selection(auth, expected, group, utc_now(), rebind)
            return repo.state(auth)

        return self.registration.database.run_transaction(confirm, deadline=deadline)
