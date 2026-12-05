"""Routes of user management: password change at first sign-in, bank settings, reset, history."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.api.routers import auth, users
from shared.auth.auth_service import LoginOutcome


def test_login_tells_the_screen_to_ask_for_a_new_password():
    assert auth.next_step(LoginOutcome.PASSWORD_CHANGE_REQUIRED) == "password_change"
    assert auth.next_step(LoginOutcome.MFA_REQUIRED) == "mfa_code"
    assert auth.next_step(LoginOutcome.MFA_ENROLLMENT_REQUIRED) == "mfa_enrollment"
    assert any(r.path == "/v1/auth/password/change" for r in auth.router_v1.routes)


@pytest.mark.parametrize("value,expected", [
    ('["bank.co.in", "@sub.bank.co.in"]', ["bank.co.in", "@sub.bank.co.in"]), (["a.in"], ["a.in"]),
    ("[]", []), (None, []), ("not json", [])])
def test_the_allowed_domains_are_read_from_the_bank_setting(value, expected):
    assert users.parse_domains(value) == expected


def test_only_an_it_admin_may_reset_a_password_or_read_history():
    app = FastAPI()
    app.include_router(users.router_v1)
    app.dependency_overrides[users.get_admin_user] = lambda: {"bank_id": "kbl", "role": "ops_manager", "user_id": "m"}
    client = TestClient(app)
    assert client.post("/v1/admin/users/u1/password-reset").status_code == 403
    assert client.get("/v1/admin/users/u1/history").status_code == 403


@pytest.mark.asyncio
async def test_no_account_is_created_when_the_password_could_not_be_emailed(monkeypatch):
    monkeypatch.setattr(users.user_mail, "build_sender", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as err:
        await users.require_sender("kbl")
    assert err.value.status_code == 503


def _request(connector):
    factory = SimpleNamespace(get_connector=lambda *_: connector)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(connector_factory=factory)))


def test_a_directory_signed_in_bank_is_not_given_local_passwords():
    from shared.auth.connectors.local import LocalAuthConnector
    local = LocalAuthConnector.__new__(LocalAuthConnector)
    assert users.signs_in_with_local_password(_request(local), "SB", None) is True
    assert users.signs_in_with_local_password(_request(object()), "SB", None) is False
    bare = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    assert users.signs_in_with_local_password(bare, "SB", None) is True
