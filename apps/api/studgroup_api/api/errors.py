from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse

from studgroup_api.api.schemas import ErrorDetail, ErrorResponse


def request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    if not isinstance(value, str):
        value = str(uuid4())
        request.state.request_id = value
    return value


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    rid = request_id(request)
    body = ErrorResponse(error=ErrorDetail(code=code, message=message, request_id=rid))
    return JSONResponse(
        status_code=status,
        content=body.model_dump(),
        headers={**(headers or {}), "X-Request-ID": rid},
    )
