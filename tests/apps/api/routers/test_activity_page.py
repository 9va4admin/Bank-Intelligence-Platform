"""POST /v1/activity/page: the browser reports pages entered, left and files it saved."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.routers import activity


def _client(claims, saved):
    app = FastAPI()

    @app.middleware("http")
    async def sign_in(request, call_next):
        request.state.user = claims
        return await call_next(request)

    async def record(pool, **kwargs):
        saved.append(kwargs)
        return True

    activity.user_activity.record = record
    app.include_router(activity.router_v1)
    return TestClient(app)


def _claims(mfa=True):
    return SimpleNamespace(bank_id="kbl", user_id="asha", role="ops_manager", session_id="s", mfa_authenticated=mfa)


def test_a_page_visit_is_recorded_for_the_signed_in_user_without_the_query_string(monkeypatch):
    monkeypatch.setattr(activity.user_activity, "record", activity.user_activity.record)
    saved: list = []
    reply = _client(_claims(), saved).post("/v1/activity/page",
                                           json={"event": "ENTER", "visit_id": "v1", "page": "/cts/vault?acct=1"})
    assert reply.status_code == 204
    assert (saved[0]["user_id"], saved[0]["kind"], saved[0]["page"], saved[0]["visit_id"]) == (
        "asha", "PAGE_ENTER", "/cts/vault", "v1")


def test_without_a_full_sign_in_nothing_is_recorded(monkeypatch):
    monkeypatch.setattr(activity.user_activity, "record", activity.user_activity.record)
    saved: list = []
    for claims in (None, _claims(mfa=False)):
        reply = _client(claims, saved).post("/v1/activity/page",
                                            json={"event": "ENTER", "visit_id": "v1", "page": "/cts"})
        assert reply.status_code == 401
    assert saved == []
