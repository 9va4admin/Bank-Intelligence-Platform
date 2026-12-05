"""Suspending, reactivating and changing the limits of a sub-member bank."""
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from shared.auth.rbac import Role
from tests.apps.api.routers.test_cts_smb import _make_app, _make_ctx

ROW = {"sub_member_id": "smpl-1", "is_active": True, "return_rate_threshold": 0.15, "soft_hold_threshold": 0.25}


def _call(body, row=ROW, role=Role.OPS_MANAGER, audit=None):
    db = MagicMock(fetchrow=AsyncMock(return_value=row), execute=AsyncMock())
    app = _make_app(ctx=_make_ctx(role=role), db_pool=db)
    app.state.immudb_client = audit
    return TestClient(app).patch("/v1/cts/smb/smpl-1", json=body), db


def test_suspend_is_stored_for_this_sponsor_only_and_audited():
    audit = MagicMock()
    r, db = _call({"is_active": False}, audit=audit)
    assert r.status_code == 200, r.text
    assert r.json() == {"sub_member_id": "smpl-1", "is_active": False,
                        "return_rate_threshold": 0.15, "soft_hold_threshold": 0.25}
    assert db.execute.await_args.args[1:] == ("saraswat-coop", "smpl-1", False, 0.15, 0.25)
    audit.write_event.assert_called_once()


def test_limits_are_changed_without_touching_the_status():
    r, db = _call({"return_rate_threshold": 0.1, "soft_hold_threshold": 0.2})
    assert r.status_code == 200
    assert db.execute.await_args.args[1:] == ("saraswat-coop", "smpl-1", True, 0.1, 0.2)


def test_limits_in_the_wrong_order_or_out_of_range_are_refused():
    for body in ({"soft_hold_threshold": 0.1}, {"return_rate_threshold": 1.5}, {}):
        r, db = _call(body)
        assert r.status_code == 422, body
        db.execute.assert_not_awaited()


def test_a_bank_that_is_not_this_sponsors_is_not_found():
    r, db = _call({"is_active": False}, row=None)
    assert r.status_code == 404
    db.execute.assert_not_awaited()


def test_a_reviewer_may_not_change_a_sub_member():
    r, db = _call({"is_active": False}, role=Role.OPS_REVIEWER)
    assert r.status_code == 403
    db.execute.assert_not_awaited()


def test_a_suspended_banks_micr_prefix_still_counts_as_taken():
    from apps.api.routers.cts_smb import _SQL_SMB_TAKEN
    assert "is_active" not in _SQL_SMB_TAKEN
