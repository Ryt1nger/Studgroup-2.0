"""Same-origin delivery of the compiled UI and existing API."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from studgroup_api.main import create_app
from studgroup_worker.supervisor import supervise


class WebAssets(StaticFiles):
    async def get_response(self, path: str, scope: Scope):
        # Only HTML navigation receives the SPA shell; missing assets stay 404.
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if (
                exc.status_code != 404
                or scope["method"] not in {"GET", "HEAD"}
                or Path(path).suffix
                or path.startswith("assets/")
                or not any(
                    key == b"accept" and b"text/html" in value
                    for key, value in scope["headers"]
                )
            ):
                raise
            response = await super().get_response("index.html", scope)
            response.headers["Cache-Control"] = "no-store"
        if path in {".", "", "index.html"}:
            response.headers["Cache-Control"] = "no-store"
        return response


def create_gateway() -> Starlette:
    api = create_app()

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        # ASGI mounts do not automatically run their own lifespan.
        async with api.router.lifespan_context(api):
            async with supervise(api.state):
                yield

    return Starlette(
        routes=[
            Mount("/api", app=api),
            Mount("/", app=WebAssets(directory="/app/web", html=True)),
        ],
        lifespan=lifespan,
    )
