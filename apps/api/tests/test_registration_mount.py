import importlib.util
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import StringIO
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from test_registration_api import ORIGIN, check_error, context, launch, payload, settings

from studgroup_api.api.registration import COOKIE
from studgroup_api.main import application_path, create_app
from studgroup_api.observability import LOGGER


def mounted_api(api, prefix="/api") -> Starlette:
    # Same Mount + explicit child lifespan as the delivery gateway.
    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with api.router.lifespan_context(api):
            yield

    return Starlette(routes=[Mount(prefix, app=api)], lifespan=lifespan)


@asynccontextmanager
async def mounted_client(gateway):
    async with gateway.router.lifespan_context(gateway), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gateway),
        base_url=ORIGIN,
        headers={"Origin": ORIGIN},
        follow_redirects=False,
    ) as client:
        yield client


@pytest.mark.parametrize("path,root,expected", [
    ("/auth/telegram", "", "/auth/telegram"),
    ("/api/auth/telegram", "/api", "/auth/telegram"),
    ("/edge/api/auth/telegram/", "/edge/api", "/auth/telegram/"),
    ("/apix/auth/telegram", "/api", "/apix/auth/telegram"),
    ("/auth/telegram", "/api", "/auth/telegram"),
    ("/api", "/api", "/"),
])
def test_application_relative_path(path, root, expected):
    assert application_path({"type": "http", "path": path, "root_path": root}) == expected


@pytest.mark.anyio
@pytest.mark.parametrize("prefix", ["/api", "/edge/api"])
async def test_mounted_registration_errors_and_aliases(prefix, monkeypatch, caplog):
    stream = StringIO()
    monkeypatch.setattr(LOGGER, "handlers", [logging.StreamHandler(stream)])
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.WARNING, logger="httpx")
    api = create_app(settings(live=False))
    marker = "synthetic-private-url-marker"
    paths = [
        ("POST", "/auth/telegram"),
        ("GET", "/registration/state"),
        ("PUT", "/registration/profile"),
        ("DELETE", "/auth/session"),
        ("GET", "/registration/institutions"),
        ("PUT", "/registration/academic-group"),
        ("GET", "/registration/university-account/consent"),
        ("GET", "/registration/university-account"),
        ("PUT", "/registration/university-account"),
        ("DELETE", "/registration/university-account"),
    ]
    async with mounted_client(mounted_api(api, prefix)) as client:
        for method, route in paths:
            for suffix in ("/", "//"):
                response = await client.request(
                    method, f"{prefix}{route}{suffix}?private={marker}",
                    headers={"X-Registration-Session-ID": marker},
                )
                check_error(response, 404, "not_found")
                assert "location" not in response.headers
                assert marker not in response.text
        check_error(await client.post(prefix + "/auth/telegram", json=payload(marker)), 401, "telegram_init_data_invalid")
        check_error(await client.get(prefix + "/registration/state"), 401, "session_invalid")
        check_error(await client.post(prefix + "/auth/telegram", json=payload(launch(123456))), 503, "dependency_unavailable")
        check_error(await client.get(prefix + "/registration/state?private=" + marker), 422, "validation_error")
        check_error(await client.post(prefix + "/registration/state"), 405, "method_not_allowed")
        # Even an unexpected server failure must preserve privacy headers.
        from studgroup_api.application.registration import RegistrationService

        def fail(*args, **kwargs):
            raise RuntimeError(marker)

        with monkeypatch.context() as patch:
            patch.setattr(RegistrationService, "state", fail)
            check_error(await client.get(prefix + "/registration/state"), 500, "internal_error")
        health = await client.get(prefix + "/healthz")
        assert health.status_code == 200 and health.json() == {"status": "ok"}
        assert "cache-control" not in health.headers
        unknown = await client.get(prefix + "/unknown-" + marker)
        assert unknown.status_code == 404
        assert marker not in unknown.text
    logs = stream.getvalue() + caplog.text
    assert marker not in logs
    assert f'"route":"{prefix}/auth/telegram"' not in logs
    assert '"route":"/auth/telegram"' in logs
    assert '"route":"/registration/state"' in logs
    assert '"route":null' in logs


@pytest.mark.anyio
async def test_mounted_disabled_gate_and_errors():
    api = create_app(settings(enabled=False, live=False))
    async with mounted_client(mounted_api(api)) as client:
        check_error(await client.post("/api/auth/telegram", content=b"malformed"), 503, "registration_disabled")
        check_error(await client.get("/api/registration/state"), 503, "registration_disabled")
        check_error(await client.put("/api/registration/profile", content=b"malformed"), 503, "registration_disabled")
        check_error(await client.delete("/api/auth/session"), 503, "registration_disabled")
        check_error(await client.get("/api/registration/institutions"), 503, "registration_disabled")
        check_error(await client.put("/api/registration/academic-group", content=b"malformed"), 503, "registration_disabled")
        check_error(await client.get("/api/registration/university-account"), 503, "registration_disabled")
        check_error(await client.get("/api/registration/university-account/consent"), 503, "registration_disabled")
        check_error(await client.put("/api/registration/university-account", content=b"malformed"), 503, "registration_disabled")
        check_error(await client.delete("/api/registration/university-account"), 503, "registration_disabled")
        assert (await client.get("/api/healthz")).json() == {"status": "ok"}


def actual_gateway(source: Path, tmp_path: Path, monkeypatch, api):
    # Load the actual PR #7 gateway without copying its code into this branch.
    # Copy to the test temp directory so import cannot create pycache in the repo.
    source_copy = tmp_path / "staging_gateway.py"
    source_copy.write_bytes(source.read_bytes())
    spec = importlib.util.spec_from_file_location("sg_gateway_under_test", source_copy)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "index.html").write_text("<html>synthetic test shell</html>", encoding="utf-8")
    original_assets = module.WebAssets
    # Only substitute the local asset directory and inject the synthetic API settings.
    # Mounts, SPA routing and lifespan remain the gateway's actual implementation.
    monkeypatch.setattr(module, "WebAssets", lambda **kw: original_assets(directory=tmp_path, html=kw["html"]))
    monkeypatch.setattr(module, "create_app", lambda: api)
    return module.create_gateway()


@pytest.mark.integration
@pytest.mark.anyio
@pytest.mark.parametrize("delivery_gateway", [False, True])
async def test_mounted_full_registration(delivery_gateway, tmp_path, monkeypatch, caplog):
    if not os.getenv("SG_YDB_ENDPOINT"):
        pytest.skip("Set isolated YDB endpoint")
    api = create_app(settings())
    if delivery_gateway:
        source = os.getenv("SG_GATEWAY_SOURCE")
        if not source:
            candidate = Path(__file__).resolve().parents[3] / "infrastructure/render/staging_gateway.py"
            if not candidate.is_file():
                pytest.skip("Set SG_GATEWAY_SOURCE to the reviewed PR #7 gateway")
            source = str(candidate)
        gateway = actual_gateway(Path(source), tmp_path, monkeypatch, api)
    else:
        gateway = mounted_api(api)
    stream = StringIO()
    monkeypatch.setattr(LOGGER, "handlers", [logging.StreamHandler(stream)])
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.WARNING, logger="httpx")
    user_id = (1 << 51) + int(uuid4().hex[:10], 16)
    raw = launch(user_id)
    name = "Synthetic mount profile"
    group_code = "SYNTHETIC-" + uuid4().hex[:16].upper()
    async with mounted_client(gateway) as client:
        if delivery_gateway:
            assert (await client.get("/", headers={"Accept": "text/html"})).status_code == 200
            assert (await client.get("/registration-resume", headers={"Accept": "text/html"})).status_code == 200
            assert (await client.get("/api/missing", headers={"Accept": "text/html"})).status_code == 404
        login = await client.post("/api/auth/telegram", json=payload(raw))
        assert login.status_code == 200, login.text
        assert login.headers["Cache-Control"] == "no-store"
        assert "location" not in login.headers
        state = login.json()
        token = client.cookies.get(COOKIE)
        assert token
        flags = login.headers["Set-Cookie"].lower()
        assert all(flag in flags for flag in ("secure", "httponly", "samesite=lax", "path=/"))
        check_error(await client.get("/api/registration/state"), 409, "session_context_mismatch")
        wrong = {**context(state), "X-Registration-Session-ID": str(uuid4())}
        check_error(await client.delete("/api/auth/session", headers=wrong), 409, "session_context_mismatch")
        assert client.cookies.get(COOKIE) == token
        saved = await client.put("/api/registration/profile", json={"display_name": name}, headers=context(state))
        assert saved.status_code == 200 and saved.headers["Cache-Control"] == "no-store"
        assert saved.json()["next_step"] == "academic_group"
        restored = await client.get("/api/registration/state", headers=context(state))
        assert restored.json() == saved.json() and restored.headers["Cache-Control"] == "no-store"
        directory = await client.get("/api/registration/institutions", headers=context(state))
        assert directory.status_code == 200 and directory.headers["Cache-Control"] == "no-store"
        selection = await client.put(
            "/api/registration/academic-group",
            json={"institution_id": "ranepa", "group_code": group_code},
            headers=context(state),
        )
        assert selection.status_code == 200 and selection.headers["Cache-Control"] == "no-store"
        assert "set-cookie" not in selection.headers
        assert selection.json()["next_step"] == "university_account"
        assert selection.json()["academic_group"]["group_code"] == group_code
        assert (await client.get("/api/registration/state", headers=context(state))).json() == selection.json()
        lk_path = "/api/registration/university-account"
        docs = await client.get(lk_path + "/consent", headers=context(state))
        assert docs.status_code == 200 and docs.headers["Cache-Control"] == "no-store"
        body = {
            "login": "synthetic-mount-lk-login", "password": "synthetic-mount-lk-password",
            "expected_revision": 0, "operation_id": str(uuid4()),
            "consents": [{k: d[k] for k in ("purpose", "version", "document_sha256")} |
                         {"accepted": True} for d in docs.json()["documents"]],
        }
        lk = await client.put(lk_path, json=body, headers=context(state))
        assert lk.status_code == 200 and lk.headers["Cache-Control"] == "no-store"
        assert lk.json()["verification_status"] == "not_verified"
        assert (await client.get("/api/registration/state", headers=context(state))).json()["next_step"] == "bot_connection"
        removed = await client.delete(lk_path, headers={
            **context(state), "If-Match": '"1"', "X-Operation-ID": str(uuid4()),
        })
        assert removed.status_code == 200 and removed.json()["credentials_status"] == "not_saved"
        assert (await client.get("/api/registration/state", headers=context(state))).json()["next_step"] == "university_account"
        for path in ("/api/auth/telegram/", "/api/registration/state/", "/api/registration/profile/", "/api/auth/session/",
                     "/api/registration/institutions/", "/api/registration/academic-group/",
                     lk_path + "/", lk_path + "/consent/"):
            response = await client.get(path + "?private=synthetic-secret-query")
            check_error(response, 404, "not_found")
            assert "location" not in response.headers
        logout = await client.delete("/api/auth/session", headers=context(state))
        assert logout.status_code == 200 and logout.headers["Cache-Control"] == "no-store"
        assert "Max-Age=0" in logout.headers["Set-Cookie"]
        assert COOKIE not in client.cookies
        check_error(await client.post("/api/auth/telegram", json=payload(raw)), 409, "telegram_init_data_replayed")
    logs = stream.getvalue() + caplog.text
    for secret in (raw, token, name, str(user_id), state["registration_session_id"], group_code, "synthetic-secret-query",
                   "synthetic-mount-lk-login", "synthetic-mount-lk-password"):
        assert secret not in logs
