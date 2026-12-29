"""Step 2 routes using the one registration security and response boundary."""

from typing import Any, cast

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from studgroup_api.api.registration import (
    RegistrationRoute,
    RegistrationStateResponse,
    context_id,
    context_schema,
    cookie_token,
    projected_dto,
    responses,
    service,
    success,
)
from studgroup_api.application.academic_group import AcademicGroupService
from studgroup_api.storage.academic_group import AcademicGroupCatalog
from studgroup_api.storage.database import Database

router = APIRouter(route_class=RegistrationRoute)


class InstitutionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str


class InstitutionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    institutions: list[InstitutionResponse]


class SaveAcademicGroupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    institution_id: str = Field(min_length=1, max_length=32)
    group_code: str = Field(min_length=1, max_length=128)


def academic_service(request: Request) -> AcademicGroupService:
    return AcademicGroupService(
        service(request), AcademicGroupCatalog(cast(Database, request.app.state.database)),
        request.app.state.university_account_cipher,
    )


def group_responses(*codes: int) -> dict[int | str, dict[str, Any]]:
    result = responses(*codes)
    if 409 in result:
        result[409]["description"] = "Session context or registration step conflict; group unavailable"
    return result


@router.get(
    "/registration/institutions", response_model=InstitutionsResponse,
    operation_id="listRegistrationInstitutions",
    responses={200: success(), **group_responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def list_institutions(request: Request) -> InstitutionsResponse:
    institutions = academic_service(request).institutions(cookie_token(request), context_id(request))
    return InstitutionsResponse(institutions=[
        InstitutionResponse(id=item.id, name=item.name) for item in institutions
    ])


@router.put(
    "/registration/academic-group", response_model=RegistrationStateResponse,
    operation_id="saveRegistrationAcademicGroup",
    responses={200: success(), **group_responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def save_academic_group(request: Request, body: SaveAcademicGroupRequest) -> RegistrationStateResponse:
    return projected_dto(request, academic_service(request).save(
        cookie_token(request), context_id(request), body.institution_id, body.group_code,
    ))
