"""User changes are recorded for the access report; an RBI examiner's engagement dates reach the session."""
import datetime as dt
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from apps.api.routers import cts_deps, users
from modules.cts import report_service as rs
from shared.auth.rbac import BankType, Role, UserContext


def test_a_change_is_described_without_names_or_emails():
    before = {"role": "ops_reviewer", "pu_id": "PU1", "branch_ids": [], "is_active": True, "display_name": "A Person"}
    after = dict(before, role="ops_manager", is_active=False, display_name="Another Person")
    text = users._describe_change(before, after)
    assert "role=ops_reviewer>ops_manager" in text and "is_active=True>False" in text
    assert "Person" not in text and "NAME_CHANGED" in text


@pytest.mark.parametrize("role,dates,ok", [
    ("rbi_examiner", (dt.date(2026, 1, 1), dt.date(2026, 1, 31), dt.date(2026, 3, 1)), True),
    ("rbi_examiner", (None, None, None), True),
    ("rbi_examiner", (dt.date(2026, 1, 1), None, None), False),
    ("rbi_examiner", (dt.date(2026, 2, 1), dt.date(2026, 1, 1), dt.date(2026, 3, 1)), False),
    ("ops_manager", (dt.date(2026, 1, 1), dt.date(2026, 1, 31), dt.date(2026, 3, 1)), False),
])
def test_engagement_dates_are_for_examiners_and_come_as_a_set(role, dates, ok):
    if ok:
        users._check_engagement(role, *dates)
    else:
        with pytest.raises(HTTPException) as err:
            users._check_engagement(role, *dates)
        assert err.value.status_code == 422


async def _context(row, role=Role.RBI_EXAMINER):
    conn = MagicMock()
    conn.fetchrow = AsyncMock(return_value=row)
    request = MagicMock()
    pool = request.app.state.db_pool_platform
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    user = UserContext(user_id="e", role=role, bank_id="kbl", bank_type=BankType.SB)
    return await cts_deps.get_current_user_context(request, user)


def _row(**dates):
    return dict({"pu_ids": [], "branch_ids": [], "is_active": True, "engagement_data_from": None,
                 "engagement_data_to": None, "engagement_ends_on": None}, **dates)


@pytest.mark.asyncio
async def test_an_examiner_with_a_live_engagement_gets_reports_for_those_dates():
    ctx = await _context(_row(engagement_data_from=dt.date(2026, 1, 1), engagement_data_to=dt.date(2026, 1, 31),
                              engagement_ends_on=dt.date(2099, 1, 1)))
    assert rs.reports_for(ctx)
    assert rs.clamp_dates(ctx, dt.date(2025, 1, 1), dt.date(2027, 1, 1)) == (dt.date(2026, 1, 1), dt.date(2026, 1, 31))


@pytest.mark.asyncio
@pytest.mark.parametrize("dates", [{}, {"engagement_data_from": dt.date(2020, 1, 1),
                                        "engagement_data_to": dt.date(2020, 1, 31),
                                        "engagement_ends_on": dt.date(2020, 2, 1)}])
async def test_an_examiner_without_a_live_engagement_gets_no_reports(dates):
    assert rs.reports_for(await _context(_row(**dates))) == []
