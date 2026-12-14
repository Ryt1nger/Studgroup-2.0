"""Native local YDB/PG composition, fake bot transport and internal fixture proof only."""
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from test_academic_group_api import app as group_app
from test_academic_group_api import choose, code
from test_registration_api import client_for, context
from test_telegram_live import (
    BOT_ID,
    SECRET,
    FakeTransport,
    configuration,
    member,
    signed_init_data,
    start_update,
)
from test_telegram_live_prerequisites import evidence
from test_university_account_api import PATH as LK_PATH
from test_university_account_api import body_for, deletion
from test_ydb_storage import synthetic_id

from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_live_identity import live_registration_service
from studgroup_api.adapters.telegram_updates import Outcome
from studgroup_api.api.registration import COOKIE, dto
from studgroup_api.domain.registration import (
    TEST_CONSENT_VERSION,
    RegistrationCode,
    RegistrationError,
)
from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError
from studgroup_api.storage.telegram_connection_pg import PostgresTelegramGroups
from studgroup_api.storage.ydb_repository import YdbRepository
from studgroup_api.telegram_live_boundary import LiveConnectionBoundary, saved_group_connection

app = group_app
pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_live_protocol_with_native_stores_and_existing_replay_guard(app):
    uid, chat = synthetic_id(), -synthetic_id()
    cfg = configuration()
    store = app.state.registration_store
    registration = live_registration_service(store, cfg)

    def now():
        return datetime.now(UTC)

    raw = signed_init_data(
        auth_date=str(int(now().timestamp())), query_id=uuid4().hex,
        user=json.dumps({"id": uid, "first_name": "Fixture"}),
    )
    state, cookie = registration.authenticate(raw, TEST_CONSENT_VERSION, True, None, None)
    assert cookie is not None
    with pytest.raises(RegistrationError) as exc:
        registration.authenticate(raw, TEST_CONSENT_VERSION, True, None, None)
    assert exc.value.code == RegistrationCode.REPLAY
    same, new_cookie = registration.authenticate(
        raw, TEST_CONSENT_VERSION, True, cookie, str(state.registration_session_id),
    )
    assert same.registration_session_id == state.registration_session_id and new_cookie is None

    async with client_for(app) as client:
        client.cookies.set(COOKIE, cookie)
        initial = dto(state).model_dump(mode="json")
        profile = await client.put("/registration/profile", json={"display_name": "Fixture student"},
                                   headers=context(initial))
        assert profile.status_code == 200
        chosen = await choose(client, profile.json(), code())
        assert chosen.status_code == 200
        selection = chosen.json()
        assert (await client.put(LK_PATH, json=await body_for(client, selection),
                                 headers=context(selection))).status_code == 200
        group = UUID(selection["academic_group"]["id"])
        groups = PostgresTelegramGroups(app.state.database, now)
        assert saved_group_connection(groups, group) == "not_linked"

        # ONLY in this test: explicit independent attestation fixture.
        # This is not a real LK verification or a public route/config override.
        snapshot = replace(evidence(state.user_id, group),
                           account_revision=1, verified_account_revision=1,
                           valid_until=now() + timedelta(hours=1))

        def provider(repo, user, selected_group, version):
            assert (user, selected_group, version) == (state.user_id, group, 1)
            account = repo.university_account_state(user, "ranepa")
            if not account.saved or account.revision != snapshot.account_revision:
                return replace(snapshot, storage=None, access=None)
            return snapshot

        fake = FakeTransport()
        fake.members[chat, BOT_ID] = member(BOT_ID, "administrator")
        fake.members[chat, uid] = member(uid, "creator")
        api = TelegramBotAPI(cfg, fake)
        api.verify_identity()
        boundary = LiveConnectionBoundary(
            store, groups, api, registration.require_active_group,
            YdbRepository.get_group_selection, now, enrollment=provider,
            isolated_test_bot_approved=True,
        )
        with pytest.raises(ConnectionError):
            boundary.for_synthetic_events()
        service, sid = boundary.for_request(cookie, selection["registration_session_id"])
        issued = service.issue(sid)
        token = parse_qs(urlsplit(issued.launch_url).query)["startgroup"][0]
        update = start_update(token, actor=uid, chat_id=chat, update_id=uuid4().int % (1 << 64))
        update["message"]["date"] = int(now().timestamp())
        handler = boundary.update_handler()
        body = json.dumps(update).encode()
        assert handler.handle([SECRET], body) == Outcome.CANDIDATE
        assert handler.handle([SECRET], body) == Outcome.CANDIDATE
        assert saved_group_connection(groups, group) == "not_linked"
        candidate = service.state(sid)
        assert candidate.candidate_id is not None
        assert service.confirm(sid, candidate.candidate_id).status == "verified"
        assert saved_group_connection(groups, group) == "linked"
        assert service.verify(sid).status == "verified"
        assert (await client.delete(LK_PATH, headers=deletion(selection, 1))).status_code == 200
        with pytest.raises(ConnectionError) as exc:
            service.verify(sid)
        assert exc.value.code == ConnectionCode.CONSENTS_REQUIRED
        assert groups.binding(group).chat_id == chat
