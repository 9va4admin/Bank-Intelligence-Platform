"""Full account number for the reviewer: encrypted at rest, shown per opened item, every view audited."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.api.routers import cts_inward
from shared.auth.rbac import BankType
from shared.crypto.envelope import EnvelopeCipher, FieldContext
from tests.apps.api.routers.test_review_maker_checker import BANK, CFG_OFF, _client, _meta
from tests.modules.cts.allocation.fake_redis import FakeRedis
from tests.shared.crypto.test_envelope import FakeProvider

PROVIDER = FakeProvider()
CIPHER = EnvelopeCipher({"a/k": PROVIDER}, "a/k")
NUMBER = "0531010123456789"
URL = "/v1/cts/review/I-1/account"


def _blob(iid="I-1"):
    ctx = FieldContext(bank_id=BANK, table="cts.instrument_account", column="account_number", record_id=iid)
    return asyncio.run(CIPHER.encrypt(NUMBER.encode(), ctx))


class _Pool:
    def __init__(self, blob): self.conn = MagicMock(); self.conn.fetchval = AsyncMock(return_value=blob)
    def acquire(self):
        conn = self.conn
        class A:
            async def __aenter__(s): return conn
            async def __aexit__(s, *x): return False
        return A()


@pytest.fixture(autouse=True)
def _cipher(monkeypatch):
    PROVIDER.down = False
    monkeypatch.setattr(cts_inward, "get_cipher", AsyncMock(return_value=CIPHER))


def _setup(role="ops_reviewer", blob="default", running=True, memo=None, audit=None, pus=("ALL",), item_pu=None):
    redis = FakeRedis()
    _meta(redis, **({"pu_id": item_pu} if item_pu else {}))
    client = _client("u1", redis, CFG_OFF, role)
    state = client.app_state
    description = MagicMock(memo={"bank_id": BANK, **(memo or {})})
    description.status.name = "RUNNING" if running else "COMPLETED"
    handle = MagicMock(); handle.describe = AsyncMock(return_value=description)
    state.temporal_client = MagicMock(); state.temporal_client.get_workflow_handle = MagicMock(return_value=handle)
    state.db_pool_cts = _Pool(_blob() if blob == "default" else blob)
    state.immudb_client = audit if audit is not None else MagicMock()
    from apps.api.routers.cts_deps import get_current_user_context
    ctx = client.app.dependency_overrides[get_current_user_context]()
    ctx.pu_ids = list(pus)
    return client, state, ctx


@pytest.mark.parametrize("role", ["ops_reviewer", "ops_manager"])
def test_reviewer_sees_full_number_and_view_is_audited_without_it(role):
    client, state, _ = _setup(role)
    response = client.get(URL)
    assert response.status_code == 200 and response.json()["account_number"] == NUMBER
    assert response.headers["Cache-Control"] == "no-store"
    (record,), _ = state.immudb_client.write_event.call_args
    assert record["event_type"] == "CTS_ACCOUNT_VIEWED" and record["payload"]["user_id"] == "u1"
    assert NUMBER not in str(record)


@pytest.mark.parametrize("role", ["fraud_analyst", "bank_it_admin", "compliance_officer"])
def test_other_roles_are_refused(role):
    client, state, _ = _setup(role)
    assert client.get(URL).status_code == 403
    state.immudb_client.write_event.assert_not_called()


def test_number_is_not_shown_if_the_view_cannot_be_audited():
    audit = MagicMock(); audit.write_event.side_effect = RuntimeError("immudb down")
    client, _, _ = _setup(audit=audit)
    response = client.get(URL)
    assert response.status_code == 503 and NUMBER not in response.text


@pytest.mark.parametrize("kwargs", [
    {"running": False},                                   # decided: no longer waiting for review
    {"memo": {"bank_id": "other"}},
    {"pus": ("PU2",), "item_pu": "PU1"},                  # outside the reviewer's processing units
    {"blob": None},                                       # processed before numbers were kept
])
def test_not_available_is_404_and_nothing_audited(kwargs):
    client, state, _ = _setup(**kwargs)
    assert client.get(URL).status_code == 404
    state.immudb_client.write_event.assert_not_called()


def test_sub_member_user_cannot_read_another_sub_members_item():
    client, _, ctx = _setup(memo={"smb_id": "smb-b"})
    ctx.bank_type = BankType.SMB; ctx.bank_id = "smb-a"; ctx.sponsor_bank_id = BANK
    assert client.get(URL).status_code == 404


def test_key_service_down_is_503():
    client, _, _ = _setup()
    PROVIDER.down = True
    CIPHER._read.clear()
    assert client.get(URL).status_code == 503


def test_value_belonging_to_another_instrument_is_not_shown():
    client, _, _ = _setup(blob=_blob("I-2"))
    response = client.get(URL)
    assert response.status_code == 503 and NUMBER not in response.text
