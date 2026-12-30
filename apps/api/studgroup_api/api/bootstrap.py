"""Authenticated status and idempotent completion. No client-supplied evidence."""

from datetime import UTC, datetime
from typing import Literal, cast

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from studgroup_api.api.registration import (
    RegistrationRoute,
    RegistrationStateResponse,
    context_id,
    context_schema,
    cookie_token,
    dto,
    responses,
    service,
    success,
)
from studgroup_api.application.bootstrap import BootstrapService, PreparationState
from studgroup_api.domain.bootstrap import JobStage, JobStatus, JobView
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError
from studgroup_api.onboarding_boundary import OnboardingBoundary
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.database import Database
from studgroup_api.storage.telegram_connection_pg import PostgresTelegramGroups
from studgroup_api.storage.ydb import YdbStore

router = APIRouter(route_class=RegistrationRoute)


class EmptyPreparationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PreparationJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: JobStatus
    stage: JobStage
    attempts: int
    error_code: str | None


class PreparationStateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shared: PreparationJobResponse
    personal: PreparationJobResponse
    registration_complete: bool
    access_scope: Literal["registration", "product"]
    can_complete: bool
    blockers: list[str]


def bootstrap_service(request: Request) -> BootstrapService:
    database = cast(Database, request.app.state.database)
    registration = service(request)
    return BootstrapService(
        registration, cast(YdbStore, request.app.state.registration_store),
        PublicQueue(database, require_payload=registration.consent_version is None),
        PostgresTelegramGroups(database, lambda: datetime.now(UTC)),
    )


def job_dto(job: JobView) -> PreparationJobResponse:
    return PreparationJobResponse(status=job.status, stage=job.stage, attempts=job.attempts, error_code=job.error_code)


def preparation_dto(state: PreparationState) -> PreparationStateResponse:
    return PreparationStateResponse(
        shared=job_dto(state.shared), personal=job_dto(state.personal),
        registration_complete=state.registration_complete, access_scope=state.access_scope,
        can_complete=state.can_complete, blockers=list(state.blockers),
    )


@router.get(
    "/registration/preparation", response_model=PreparationStateResponse,
    operation_id="getRegistrationPreparation",
    responses={200: success(), **responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def preparation(request: Request) -> PreparationStateResponse:
    boundary = getattr(request.app.state, "onboarding_boundary", None)
    if isinstance(boundary, OnboardingBoundary):
        try:
            boundary.reconcile(cookie_token(request), context_id(request))
        except ConnectionError as error:
            if error.code not in {ConnectionCode.CHAT_CONFLICT, ConnectionCode.EXPIRED, ConnectionCode.PENDING}:
                raise DependencyUnavailable() from None
    return preparation_dto(bootstrap_service(request).inspect(
        cookie_token(request), context_id(request), reconcile=True,
    ).preparation)


@router.post(
    "/registration/complete", response_model=RegistrationStateResponse,
    operation_id="completeRegistration",
    responses={200: success(), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def complete(request: Request, body: EmptyPreparationRequest) -> RegistrationStateResponse:
    return dto(bootstrap_service(request).inspect(
        cookie_token(request), context_id(request), complete=True,
    ).state)
