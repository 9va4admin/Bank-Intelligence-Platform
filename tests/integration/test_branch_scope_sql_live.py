"""The branch-limited hold and mismatch queries run on the real database (stand-ins cannot see SQL errors)."""
from types import SimpleNamespace

import pytest

from apps.api.routers import cts_holds
from shared.auth.rbac import BankType, Role, UserContext
from tests.integration.test_sign_in_records_live import _Pool, conn, pytestmark  # noqa: F401


@pytest.mark.asyncio
async def test_the_branch_limited_queries_are_valid_sql(conn):  # noqa: F811
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool_cts=_Pool(conn))))
    ctx = UserContext(user_id="b", role=Role.BRANCH_MANAGER, bank_id="zzbr", bank_type=BankType.SB, branch_ids=["BR1"])
    assert (await cts_holds.list_holds(request, ctx=ctx)).total == 0
    assert (await cts_holds.list_mismatches(request, branch_id=None, ctx=ctx)).total == 0
