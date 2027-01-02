"""Step 3 HTTP routes; no plaintext credential response or verification endpoint."""

import re
from collections.abc import Callable
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from studgroup_api.adapters.university_account_crypto import EnvelopeCipher
from studgroup_api.api.registration import (
    RegistrationRoute,
    context_id,
    context_schema,
    cookie_token,
    gate,
    responses,
    service,
    success,
)
from studgroup_api.application.university_account import (
    RegistrationAccountStore,
    UniversityAccountService,
)
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.university_account import (
    MAX_REVISION,
    AccountError,
    AccountView,
    ConsentInput,
    ConsentStatus,
    Credentials,
    Purpose,
    SessionProof,
)

router = APIRouter(route_class=RegistrationRoute)
PATH = "/registration/university-account"
T = TypeVar("T")


class ConsentDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Purpose
    version: str
    document_sha256: str
    text: str
    synthetic: bool


class ConsentDocumentsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents: list[ConsentDocumentResponse]


class UniversityAccountResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credentials_status: Literal["not_saved", "saved"]
    verification_status: Literal["not_verified", "verified"]
    revision: int = Field(ge=0, le=MAX_REVISION)
    storage_consent_status: ConsentStatus
    access_consent_status: ConsentStatus


class ConsentAcceptance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    purpose: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=64)
    document_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    accepted: bool


class SaveUniversityAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    login: str = Field(min_length=1, max_length=256, repr=False, json_schema_extra={"writeOnly": True})
    password: str = Field(min_length=1, max_length=1024, repr=False, json_schema_extra={"writeOnly": True})
    expected_revision: int = Field(ge=0, le=MAX_REVISION)
    operation_id: str = Field(min_length=36, max_length=36)
    consents: list[ConsentAcceptance] = Field(min_length=2, max_length=2)


ERROR_CODES = {
    "university_consent_required": RegistrationCode.LK_CONSENT,
    "university_account_revision_conflict": RegistrationCode.LK_REVISION,
    "operation_id_conflict": RegistrationCode.LK_OPERATION,
    "credential_encryption_unavailable": RegistrationCode.LK_ENCRYPTION,
    "revision_exhausted": RegistrationCode.LK_REVISION,
    "validation_error": RegistrationCode.VALIDATION,
    "session_context_mismatch": RegistrationCode.CONTEXT_MISMATCH,
    "registration_disabled": RegistrationCode.DISABLED,
}


def safe_call(callback: Callable[[], T]) -> T:
    try:
        return callback()
    except AccountError as exc:
        code = ERROR_CODES.get(str(exc))
        if code is None:
            raise RuntimeError("University account invariant failure") from None
        raise RegistrationError(code) from None


def account_service(request: Request) -> UniversityAccountService:
    settings = gate(request)
    cipher = cast(EnvelopeCipher | None, request.app.state.university_account_cipher)
    if cipher is None:
        raise RegistrationError(RegistrationCode.LK_ENCRYPTION)
    return UniversityAccountService(
        RegistrationAccountStore(service(request)), cipher,
        login_page=request.app.state.ranepa_test_page,
        environment=settings.environment, enabled=settings.registration_test_enabled or bool(settings.registration_client_origin) or settings.staging_client,
    )


def proof(request: Request) -> SessionProof:
    return SessionProof(cookie_token(request), context_id(request))


def canonical_uuid(value: str) -> UUID:
    try:
        result = UUID(value)
    except ValueError:
        raise RegistrationError(RegistrationCode.VALIDATION) from None
    if str(result) != value:
        raise RegistrationError(RegistrationCode.VALIDATION)
    return result


def account_dto(view: AccountView) -> UniversityAccountResponse:
    return UniversityAccountResponse.model_validate({
        "credentials_status": view.credentials_status,
        "verification_status": view.verification_status,
        "revision": view.revision,
        "storage_consent_status": view.storage_consent_status,
        "access_consent_status": view.access_consent_status,
    })


def read_parameters() -> dict[str, Any]:
    schema = context_schema(True)
    schema["parameters"].append({
        "name": "X-Operation-ID", "in": "header", "required": False,
        "schema": {"type": "string", "format": "uuid"},
        "description": "Optional prior PUT ID. 409 unless that save owns the current revision.",
    })
    return schema


def delete_parameters() -> dict[str, Any]:
    schema = context_schema(True)
    schema["parameters"] += [
        {"name": "If-Match", "in": "header", "required": True,
         "schema": {"type": "string"}, "description": "Quoted current account revision"},
        {"name": "X-Operation-ID", "in": "header", "required": True,
         "schema": {"type": "string", "format": "uuid"}},
    ]
    return schema


@router.get(
    PATH + "/consent", response_model=ConsentDocumentsResponse,
    operation_id="getUniversityAccountConsent",
    responses={200: success(), **responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def documents(request: Request) -> ConsentDocumentsResponse:
    docs = safe_call(lambda: account_service(request).documents(proof(request)))
    return ConsentDocumentsResponse(documents=[
        ConsentDocumentResponse(purpose=d.purpose, version=d.version,
                                document_sha256=d.digest, text=d.text, synthetic=gate(request).registration_test_enabled)
        for d in docs
    ])


@router.get(
    PATH, response_model=UniversityAccountResponse, operation_id="getUniversityAccount",
    responses={200: success(), **responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=read_parameters(),
)
def state(request: Request) -> UniversityAccountResponse:
    operations = request.headers.getlist("x-operation-id")
    if len(operations) > 1:
        raise RegistrationError(RegistrationCode.VALIDATION)
    save_id = canonical_uuid(operations[0]) if operations else None
    return account_dto(safe_call(lambda: account_service(request).state(proof(request), save_id)))


@router.put(
    PATH, response_model=UniversityAccountResponse, operation_id="saveUniversityAccount",
    responses={200: success(), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def save(request: Request, body: SaveUniversityAccountRequest) -> UniversityAccountResponse:
    try:
        consents = tuple(ConsentInput(Purpose(c.purpose), c.version, c.document_sha256, c.accepted)
                         for c in body.consents)
    except ValueError:
        raise RegistrationError(RegistrationCode.LK_CONSENT) from None
    operation = canonical_uuid(body.operation_id)
    return account_dto(safe_call(lambda: account_service(request).save(
        proof(request), Credentials(body.login, body.password), consents,
        body.expected_revision, operation,
    )))


@router.delete(
    PATH, response_model=UniversityAccountResponse, operation_id="deleteUniversityAccount",
    responses={200: success(), **responses(401, 403, 409, 413, 422, 503, 500)},
    openapi_extra=delete_parameters(),
)
def delete(request: Request) -> UniversityAccountResponse:
    revisions = request.headers.getlist("if-match")
    operations = request.headers.getlist("x-operation-id")
    if len(revisions) != 1 or len(operations) != 1 or not re.fullmatch(r'"(?:0|[1-9][0-9]{0,15})"', revisions[0]):
        raise RegistrationError(RegistrationCode.VALIDATION)
    revision = int(revisions[0][1:-1])
    operation = canonical_uuid(operations[0])
    return account_dto(safe_call(lambda: account_service(request).delete(
        proof(request), revision, operation,
    )))
