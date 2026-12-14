from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from studgroup_api.adapters.ranepa_access import CABINET_URL
from studgroup_api.application.university_account import UniversityAccountService
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.university_account import (
    DOCUMENTS,
    AccountError,
    AccountState,
    AuthorizedContext,
    ConsentInput,
    Credentials,
    Operation,
    SessionProof,
)


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("ok", None),
        ("captcha", RegistrationCode.LK_ACTION),
        ("rejected", RegistrationCode.LK_REJECTED),
        ("redirect", RegistrationCode.LK_UNAVAILABLE),
        ("existing", RegistrationCode.LK_UNAVAILABLE),
        ("crash", RegistrationCode.LK_UNAVAILABLE),
        ("replay", None),
        ("consent", None),
    ],
)
def test_step_three(case, error):
    page = MagicMock()
    page.url = "about:blank"
    closed = []

    async def goto(*args, **kwargs):
        page.url = "https://example.invalid" if case == "redirect" else CABINET_URL
        return SimpleNamespace(status=200)

    page.goto = goto
    page.title = AsyncMock(return_value="Captcha" if case == "captcha" else "")
    body, password, avatar = MagicMock(), MagicMock(), MagicMock()
    body.inner_text = AsyncMock(side_effect=[
        "Логин", "Неверный пароль" if case == "rejected" else "Личный кабинет",
    ])
    password.first.is_visible = AsyncMock(side_effect=[case != "existing", False])
    password.fill = AsyncMock()
    avatar.first.is_visible = AsyncMock(return_value=True)
    page.locator.side_effect = lambda name: {
        "body": body, 'input[type="password"]': password, ".mobile-header__avatar": avatar,
    }[name]
    page.get_by_placeholder.return_value.fill = AsyncMock()
    submit = AsyncMock()
    page.get_by_role.return_value.click = submit

    @asynccontextmanager
    async def browser():
        try:
            if case == "crash":
                raise RuntimeError("private-sentinel")
            yield page
        finally:
            closed.append(True)

    store, repo, cipher = MagicMock(), MagicMock(), MagicMock()
    store.run_transaction.side_effect = lambda callback: callback(repo)
    repo.authorize.return_value = AuthorizedContext(uuid4(), "ranepa", uuid4(), uuid4())
    repo.state.return_value = AccountState()
    operation = uuid4()
    repo.operation.return_value = Operation(operation, "save", 0, 1) if case == "replay" else None
    service = UniversityAccountService(
        store, cipher, environment="test", enabled=True, login_page=browser
    )
    consents = tuple(ConsentInput(d.purpose, d.version, d.digest, True) for d in DOCUMENTS)
    args = (SessionProof(None, None), Credentials("synthetic", "private-sentinel"),
            () if case == "consent" else consents, 0, operation)
    if error:
        with pytest.raises(RegistrationError) as caught:
            service.save(*args)
        assert caught.value.code == error
        assert "private-sentinel" not in str(caught.value)
    elif case == "consent":
        with pytest.raises(AccountError):
            service.save(*args)
    else:
        assert service.save(*args).verification_status == "not_verified"
    assert len(closed) == int(case not in {"replay", "consent"})
    assert submit.await_count == int(case in {"ok", "rejected"})
    assert repo.apply.call_count == cipher.seal.call_count == int(case == "ok")
