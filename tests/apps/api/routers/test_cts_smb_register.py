"""Registering a sub-member: the system generates the ID, and "registered" means it was stored."""
import re
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from tests.apps.api.routers.test_cts_smb import _make_app

BODY = {"bank_name": "Sample Co-op Bank", "micr_prefix": "400123", "ifsc_prefix": "SMPL"}


def _db(existing=None, fail=False):
    conn = MagicMock()
    conn.fetchrow = AsyncMock(return_value=existing)
    conn.execute = AsyncMock(side_effect=Exception("down") if fail else None)
    conn.transaction.return_value = MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False))
    db = MagicMock()
    db.acquire.return_value = MagicMock(__aenter__=AsyncMock(return_value=conn),
                                        __aexit__=AsyncMock(return_value=False))
    return db, conn


def _post(db, body):
    return TestClient(_make_app(db_pool=db), raise_server_exceptions=False).post("/v1/cts/smb", json=body)


def test_the_id_is_generated_and_the_sponsor_is_the_signed_in_bank():
    db, conn = _db()
    first, second = _post(db, BODY), _post(db, BODY)
    assert first.status_code == 201
    smb_id = first.json()["sub_member_id"]
    assert re.fullmatch(r"smpl-[0-9a-f]{8}", smb_id)
    assert second.json()["sub_member_id"] != smb_id
    inserted = conn.execute.await_args_list[0].args
    assert inserted[1:5] == (smb_id, "saraswat-coop", "Sample Co-op Bank", "saraswat-coop")
    assert conn.transaction.called


def test_a_sponsor_named_by_the_caller_is_ignored():
    db, conn = _db()
    assert _post(db, {**BODY, "sponsor_bank_id": "someone-else"}).status_code == 201
    assert conn.execute.await_args_list[0].args[4] == "saraswat-coop"


def test_a_micr_prefix_or_id_already_registered_is_refused_and_nothing_is_written():
    db, conn = _db(existing={"sub_member_id": "other"})
    assert _post(db, BODY).status_code == 409
    conn.execute.assert_not_awaited()


def test_a_micr_prefix_that_is_not_digits_is_refused():
    db, conn = _db()
    assert _post(db, {**BODY, "micr_prefix": "SMPL"}).status_code == 422
    conn.execute.assert_not_awaited()


def test_without_a_database_nothing_is_reported_as_registered():
    assert _post(None, BODY).status_code == 503
