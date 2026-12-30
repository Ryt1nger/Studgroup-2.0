from typing import cast

from fastapi import APIRouter, Request

from studgroup_api.api.schemas import ErrorResponse, HealthResponse
from studgroup_api.application.health import ensure_ready
from studgroup_api.domain.health import DependencyUnavailable, ReadinessProbe

router = APIRouter()


@router.get(
    "/healthz",
    response_model=HealthResponse,
    operation_id="healthz",
    responses={500: {"model": ErrorResponse}},
)
def healthz() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get(
    "/readyz",
    response_model=HealthResponse,
    operation_id="readyz",
    responses={
        503: {"model": ErrorResponse, "description": "Database unavailable"},
        500: {"model": ErrorResponse},
    },
)
def readyz(request: Request) -> HealthResponse:
    if not getattr(request.app.state, "worker_alive", lambda: True)():
        raise DependencyUnavailable()
    ensure_ready(cast(ReadinessProbe, request.app.state.database))
    ensure_ready(cast(ReadinessProbe, request.app.state.registration_store))
    return HealthResponse(status="ok")
