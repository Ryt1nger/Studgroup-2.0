"""Private, network-free fixture: browser + ASGI + actual owner bridge + login flow."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from playwright.async_api import async_playwright
from test_registration_domain import TEST_KEY, proof_fields, signed

import studgroup_api.manual.ranepa_manual_captcha as module
from studgroup_api.adapters.admin_diagnostics import Code, Config
from studgroup_api.adapters.ranepa_access import CABINET_URL, CabinetStatus
from studgroup_api.adapters.ranepa_registration import _check
from studgroup_api.application.lease_guard import guarded, lease_guard
from studgroup_api.application.lk_worker import cookie_state
from studgroup_api.domain.university_account import Credentials
from studgroup_api.manual.ranepa_manual_captcha import ManualBridge
from studgroup_api.manual.routes import router
from studgroup_api.staging_targets import PILOT_ORIGIN


async def verify(browser, width, when, native):
    ctx = await browser.new_context(
        viewport={"width": 1200, "height": 960}, service_workers="block"
    )
    tab = await ctx.new_page()
    admin = await browser.new_page(
        viewport={"width": width, "height": 750},
        is_mobile=True,
        has_touch=True,
        service_workers="block",
    )
    admin.set_default_timeout(6000)
    notices = []
    renewals = []
    checks = []
    contexts = []
    responses = []
    bridge = ManualBridge()
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.controls = bridge.handle
    valid = signed(proof_fields(123, datetime.now(UTC)))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PILOT_ORIGIN)

    async def owner_mock(route):
        req = route.request
        if req.url == "https://telegram.org/js/telegram-web-app.js":
            return await route.fulfill(
                content_type="application/javascript",
                body="window.Telegram={WebApp:{ready(){},expand(){},initData:"
                + json.dumps(valid)
                + "}};",
            )
        if req.url.startswith(PILOT_ORIGIN + "/api/manual/"):
            headers = await req.all_headers()
            res = await client.request(
                req.method,
                req.url,
                content=req.post_data_buffer,
                headers={
                    "origin": headers.get("origin", ""),
                    "content-type": headers.get("content-type", ""),
                },
            )
            responses.append((req.method, res.status_code))
            return await route.fulfill(
                status=res.status_code, headers=dict(res.headers), body=res.content
            )
        await route.abort()

    await admin.context.route("**/*", owner_mock)
    html_login = """<input placeholder="Логин"><input type=password><button onclick="clicked()">Войти</button>"""
    challenge = """<div class="cpt"><div class="main" style="width:360px;height:340px;background:#aabbcc" onmouseup="human()">Captcha</div></div>"""
    if native:
        # The two one-shot controls from the old isolated fixture.
        picture = await tab.evaluate("""() => {
            const image = document.createElement('canvas');
            image.width = image.height = 200;
            image.getContext('2d').fillRect(20,20,50,50);
            return image.toDataURL();
        }""")
        challenge = f"""
        <style>
          .card {{ width:380px; height:440px; }}
          input[type=range] {{ appearance:none; width:300px; height:30px; display:block; }}
          input[type=range]::-webkit-slider-thumb {{
            appearance:none; width:60px; height:30px; background:#777;
          }}
        </style>
        <div class="card">
          <p>Используйте ползунки</p>
          <span class="img-left-block"><img width="100" class="img-left" src="{picture}"></span>
          <span class="img-right-block"><img width="100" class="img-right" src="{picture}"></span>
          <input type="range" min="0" max="360" step="0.5" value="0"
                 class="slider-top" onchange="this.disabled=true">
          <input type="range" min="0" max="360" step="0.5" value="0"
                 class="slider-bottom" onchange="this.disabled=true;human()">
        </div>"""
    private = """<div class="mobile-header__avatar">Личный кабинет</div>"""

    async def portal(route):
        if route.request.url != CABINET_URL:
            return await route.abort()
        values = {c["name"] for c in await ctx.cookies()}
        show = (
            private
            if "private" in values
            else challenge
            if when == "before" and "human" not in values
            else html_login
        )
        code = """<script>
          const setup = FIXTURE_CONFIG;
          function human() {
            setTimeout(() => {
              document.cookie = 'human=fixture;path=/;secure';
              if (setup.before) document.body.innerHTML = setup.login;
              else loggedin();
            }, setup.delay);
          }
          function loggedin() {
            document.cookie = 'private=fixture;path=/;secure';
            document.body.innerHTML = setup.cabinet;
          }
          function clicked() {
            console.log('clicked');
            if (setup.before) loggedin();
            else document.body.innerHTML = setup.challenge;
          }
        </script>""".replace(
            "FIXTURE_CONFIG",
            json.dumps(
                {
                    "before": when == "before",
                    "login": html_login,
                    "delay": 1700 if when == "delay" else 30,
                    "cabinet": private,
                    "challenge": challenge,
                }
            ),
        )
        await route.fulfill(
            content_type="text/html; charset=utf-8",
            body="<!doctype html><body>" + show + code + "</body>",
        )

    await ctx.route("**/*", portal)
    clicks = []
    tab.on("console", lambda msg: clicks.append(1) if msg.text == "clicked" else None)

    @asynccontextmanager
    async def factory():
        contexts.append(tab)
        yield tab

    async def verified(page, restored):
        assert not restored and page is tab and not page.is_closed()
        state = cookie_state(await page.context.storage_state())
        assert {c["name"] for c in state["cookies"]} == {"private", "human"}
        checks.append("server-confirmed")

    with (
        patch.object(Config, "from_env", return_value=Config(TEST_KEY, 123)),
        patch.object(module, "publish", side_effect=lambda code, **kw: notices.append((code, kw))),
        lease_guard(lambda flag: renewals.append(flag) or True),
    ):
        task = asyncio.create_task(
            guarded(
                lambda: _check(
                    factory,
                    Credentials("synthetic-login", "synthetic-password"),
                    manual=bridge.offer_manual_captcha,
                    verified=verified,
                )
            )
        )
        async with asyncio.timeout(12):
            while not notices:
                if task.done():
                    raise ValueError(task.result())
                await asyncio.sleep(0.025)
        assert notices[0][0] == Code.CAPTCHA_WAITING and not task.done() and not checks
        ident = notices[0][1]["challenge"]
        await admin.goto(PILOT_ORIGIN + "/api/manual/" + str(ident))
        image = admin.locator("#challenge")
        await image.wait_for(state="visible")
        box = await image.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
        assert await admin.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not await admin.evaluate(
            "document.body.innerText.includes('synthetic-password') || localStorage.length || sessionStorage.length"
        )
        if native:
            assert await admin.locator("#preview").is_visible()
            await admin.locator("#angle-left").fill("90")
            await admin.locator("#angle-right").fill("180")
            assert not await tab.locator(".slider-top").is_disabled()
            assert (
                await admin.locator("#left").evaluate("(img)=>img.style.transform")
                == "rotate(90deg)"
            )
            await admin.locator("#submit").click()
        else:
            await admin.mouse.move(box["x"] + 40, box["y"] + 100)
            await admin.mouse.down()
            await admin.mouse.move(box["x"] + 135, box["y"] + 110)
            await admin.mouse.up()
        status = await asyncio.wait_for(task, timeout=12)
        assert (
            status == CabinetStatus.SESSION_VISIBLE
            and checks == ["server-confirmed"]
            and contexts == [tab]
            and len(clicks) == 1
        )
        assert not bridge.active and True in renewals and not renewals[-1]
        replay = await client.post(
            "/api/manual/" + str(ident) + "/state",
            headers={"origin": PILOT_ORIGIN},
            json={"init_data": valid},
        )
        assert replay.status_code == 404
        assert all(status == 200 for _, status in responses)
        print("isolated login fixture passed", width, when, "preview" if native else "direct")
    await client.aclose()
    await ctx.close()
    await admin.close()


async def run():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.getenv("TEST_CHROMIUM_EXECUTABLE"), headless=True
        )
        for width, when, native in (
            (320, "before", False),
            (390, "after", False),
            (430, "delay", False),
            (320, "before", True),
            (390, "after", True),
        ):
            await verify(browser, width, when, native)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
