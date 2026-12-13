"""Step 2 orchestration: YDB admission -> PG commit -> YDB selection."""

from time import monotonic
from typing import Protocol

from studgroup_api.application.registration import RegistrationService, utc_now
from studgroup_api.domain.academic_group import (
    Institution,
    normalize_group_code,
    valid_institution_id,
)
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import (
    AcademicGroup,
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    RegistrationStep,
)
from studgroup_api.domain.registration_store import RegistrationRepository

REQUEST_BUDGET = 8.0


class GroupCatalog(Protocol):
    def institutions(self, *, deadline: float) -> tuple[Institution, ...]: ...
    def resolve(self, institution_id: str, code: str, *, deadline: float) -> AcademicGroup: ...


class AcademicGroupService:
    def __init__(self, registration: RegistrationService, catalog: GroupCatalog) -> None:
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

        def admission(repo: RegistrationRepository) -> tuple[str, RegistrationState | None]:
            auth = self.registration.require_session(repo, token, context)
            state = repo.state(auth)
            if not valid_institution_id(institution_id):
                raise RegistrationError(RegistrationCode.INSTITUTION_NOT_SUPPORTED)
            code = normalize_group_code(group_code)
            if state.academic_group is not None:
                if (state.academic_group.institution_id, state.academic_group.group_code) != (institution_id, code):
                    raise RegistrationError(RegistrationCode.STEP_CONFLICT)
                return code, state
            if state.next_step != RegistrationStep.ACADEMIC_GROUP or state.display_name is None:
                raise RegistrationError(RegistrationCode.STEP_CONFLICT)
            return code, None

        code, prior = self.registration.database.run_transaction(admission, deadline=deadline)
        if prior is not None:
            return prior
        group = self.catalog.resolve(institution_id, code, deadline=deadline)
        if (group.institution_id, group.group_code) != (institution_id, code):
            raise RuntimeError("Catalog returned unexpected key")
        if monotonic() >= deadline:
            raise DependencyUnavailable()

        def confirm(repo: RegistrationRepository) -> RegistrationState:
            # Recheck authorization after independent PG commit. Only YDB retries this callback.
            auth = self.registration.require_session(repo, token, context)
            repo.confirm_group_selection(auth.user_id, group, utc_now())
            return repo.state(auth)

        return self.registration.database.run_transaction(confirm, deadline=deadline)
