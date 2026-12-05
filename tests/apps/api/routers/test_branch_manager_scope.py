"""A branch manager can be created (with a branch), and sees and changes only that branch's holds and mismatches."""
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from shared.auth.rbac import Role
from tests.apps.api.routers.test_cts_holds import _make_app, _make_ctx


class _Conn:
    def __init__(self):
        self.calls = []

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        return []

    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        return None


class _Pool:
    def __init__(self):
        self.conn = _Conn()

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


def _client(role, branches, pool):
    ctx = _make_ctx(role=role).model_copy(update={"branch_ids": branches})
    return TestClient(_make_app(ctx=ctx, db_pool=pool))


_CALLS = [("get", "/v1/cts/holds", None),
          ("get", "/v1/cts/mismatches", None),
          ("get", "/v1/cts/mismatches?branch_id=SOMEONE-ELSES", None),
          ("post", "/v1/cts/holds/i1/recommendation", {"branch_note": "n", "branch_recommendation": "CONFIRM"}),
          ("post", "/v1/cts/mismatches/m1/resolve", {"action": "REJECTED"})]


@pytest.mark.parametrize("method,path,body", _CALLS)
def test_a_branch_manager_is_limited_to_their_branches(method, path, body):
    pool = _Pool()
    reply = _client(Role.BRANCH_MANAGER, ["BR1"], pool).request(method.upper(), path, json=body)
    assert reply.status_code != 422, reply.text
    sql, args = pool.conn.calls[0]
    assert ["BR1"] in args and "= ANY(" in sql


def test_other_roles_are_not_limited():
    pool = _Pool()
    _client(Role.OPS_MANAGER, [], pool).get("/v1/cts/holds")
    assert pool.conn.calls[0][1][-1] is None


@pytest.mark.parametrize("role,branches,ok", [
    ("branch_manager", ["BR1"], True), ("branch_manager", [], False), ("ops_manager", [], True)])
def test_a_branch_manager_account_must_name_its_branches(role, branches, ok):
    from fastapi import HTTPException

    from apps.api.routers import users

    assert "branch_manager" in users._VALID_ROLES and "branch_manager" not in users._SMB_ROLES
    if ok:
        users._check_branches(role, branches)
    else:
        with pytest.raises(HTTPException) as err:
            users._check_branches(role, branches)
        assert err.value.status_code == 422
