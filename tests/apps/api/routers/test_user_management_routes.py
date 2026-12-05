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


def test_the_application_answers_the_user_list_with_names_emails_and_the_old_active_field():
    from apps.api.main import app
    (route,) = [r for r in app.routes if r.path == "/v1/admin/users" and "GET" in r.methods]
    assert route.endpoint.__module__ == "apps.api.routers.users"
    shown = users.UserResponse.model_json_schema(mode="serialization")["properties"]
    assert {"user_id", "email", "display_name", "bank_type", "is_active", "active", "role", "pu_id"} <= set(shown)


@pytest.mark.parametrize("role,code", [("ops_manager", 403), ("bank_it_admin", 200)])
def test_only_an_it_admin_may_list_users(role, code):
    app = FastAPI()
    app.include_router(users.router_v1)
    app.dependency_overrides[users.get_admin_user] = lambda: {"bank_id": "hdfc-bank", "role": role, "user_id": "m"}
    reply = TestClient(app).get("/v1/admin/users?active_only=false")
    assert reply.status_code == code and "password_hash" not in reply.text
    if code == 200:
        assert all(u["active"] == u["is_active"] for u in reply.json()["users"])
