"""Closed staging WebApp. Authenticate every action before using private IPC."""
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from studgroup_api.adapters.admin_diagnostics import Config
from studgroup_api.adapters.telegram_identity import verify_init_data
from studgroup_api.domain.registration import RegistrationError
from studgroup_api.staging_targets import pilot_origin

router = APIRouter(include_in_schema=False)
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; script-src 'self' https://telegram.org; "
    "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org",
}


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    init_data: str = Field(max_length=16384)
    access: str = Field(default="", max_length=64, pattern=r"^[a-zA-Z0-9_-]*$")
    frame: int = Field(default=0, ge=0, le=512)
    angle_left: int | None = Field(default=None, ge=0, le=359)
    angle_right: int | None = Field(default=None, ge=0, le=359)
    drag: list[float] | None = Field(default=None, min_length=4, max_length=4)


def disabled() -> Response:
    return JSONResponse({}, status_code=404, headers=HEADERS)


@router.get("/manual/app.js")
async def script(request: Request) -> Response:
    if getattr(request.app.state, "controls", None) is None:
        return disabled()
    return FileResponse(Path(__file__).with_name("app.js"), media_type="text/javascript", headers=HEADERS)


@router.get("/manual/{identifier}")
async def page(identifier: UUID, request: Request) -> Response:
    if getattr(request.app.state, "controls", None) is None:
        return disabled()
    return FileResponse(Path(__file__).with_name("index.html"), headers=HEADERS)


@router.post("/manual/{identifier}/{action}")
async def control(identifier: UUID, action: str, request: Request) -> Response:
    controls = getattr(request.app.state, "controls", None)
    if (controls is None or request.headers.get("origin") != pilot_origin()
            or request.headers.get("content-type") != "application/json"
            or action not in {"state", "move", "answer", "finish", "cancel"}):
        return disabled()
    try:
        conf = Config.from_env()
        if conf is None:
            return disabled()
        payload = bytearray()
        async for part in request.stream():
            if len(payload) + len(part) > 20000:
                return disabled()
            payload.extend(part)
        body = Command.model_validate_json(payload)
        if action == "answer" and (body.angle_left is None or body.angle_right is None):
            return disabled()
        proof = verify_init_data(body.init_data, conf.token, datetime.now(UTC))
        if proof.telegram_user_id != conf.admin_id:
            return disabled()
        message: dict[str, Any] = dict(id=str(identifier), action=action, digest=proof.digest.hex(),
                                      access=body.access, frame=body.frame, drag=body.drag,
                                      angle_left=body.angle_left, angle_right=body.angle_right)
        data = await asyncio.to_thread(controls, message)
        if data:
            return JSONResponse(data, headers=HEADERS)
    except (ValueError, RegistrationError, OSError, EOFError, RuntimeError):
        pass
    return disabled()
