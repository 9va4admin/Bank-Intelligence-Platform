"""Report API: sign-in, roles, unknown reports, export audit."""
import contextlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.routers import cts_reports
from apps.api.routers.cts_deps import get_current_user_context
from shared.auth.rbac import BankType, Role, UserContext


class _Conn:
    async def fetch(self, sql, *args):
        return [{"processing_unit": "PU1", "branch": "B1", "inward_items": 3}]

    async def fetchval(self, sql, *args):
        return None


class _Pool:
    @contextlib.asynccontextmanager
    async def acquire(self):
        yield _Conn()


class _Immudb:
    def __init__(self):
        self.records = []

    def write_event(self, record):
        self.records.append(record)


def _client(role=Role.OPS_MANAGER, immudb=True, signed_in=True, bank_type=BankType.SB):
    app = FastAPI()
    app.include_router(cts_reports.router_v1)
    app.state.db_pool_cts = _Pool()
    app.state.immudb_client = _Immudb() if immudb else None
    if signed_in:
        app.dependency_overrides[get_current_user_context] = lambda: UserContext(
            user_id="U1", role=role, bank_id="kbl", bank_type=bank_type)
    return TestClient(app), app


def test_sign_in_is_required():
    client, _ = _client(signed_in=False)
    assert client.get("/v1/cts/reports").status_code == 401
    assert client.get("/v1/cts/reports/daily-clearing").status_code == 401


def test_list_shows_only_the_users_reports():
    client, _ = _client(role=Role.FRAUD_ANALYST)
    assert [r["id"] for r in client.get("/v1/cts/reports").json()["reports"]] == ["fraud-alteration"]


def test_report_rows_come_back_with_every_column():
    client, _ = _client()
    body = client.get("/v1/cts/reports/daily-clearing").json()
    assert len(body["rows"][0]) == len(body["columns"]) and body["rows"][0][0] == "PU1" and body["rows"][0][-1] is None


def test_a_report_outside_the_role_looks_like_one_that_does_not_exist():
    client, _ = _client(role=Role.FRAUD_ANALYST)
    denied, unknown = client.get("/v1/cts/reports/custody"), client.get("/v1/cts/reports/nope")
    assert denied.status_code == unknown.status_code == 404 and denied.json() == unknown.json()


def test_bad_date_range_is_refused():
    client, _ = _client()
    assert client.get("/v1/cts/reports/daily-clearing?date_from=2026-12-01&date_to=2026-11-01").status_code == 422


def test_export_is_audited_and_refused_if_it_cannot_be():
    client, app = _client()
    res = client.get("/v1/cts/reports/daily-clearing/csv")
    assert res.status_code == 200 and "text/csv" in res.headers["content-type"] and res.headers["cache-control"] == "no-store"
    assert len(app.state.immudb_client.records) == 1
    client, _ = _client(immudb=False)
    assert client.get("/v1/cts/reports/daily-clearing/csv").status_code == 503
