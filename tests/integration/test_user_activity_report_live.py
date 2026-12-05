"""The activity report and the page record on the real database (rolled back)."""
import datetime as dt

import pytest

from modules.cts import report_service as rs
from shared.audit import request_origin, user_activity
from shared.auth.rbac import BankType, Role, UserContext
from tests.integration.test_sign_in_records_live import _Pool, conn, pytestmark  # noqa: F401


@pytest.mark.asyncio
async def test_page_visits_downloads_and_sign_ins_appear_with_time_on_page(conn):  # noqa: F811
    request_origin.set_origin("203.0.113.9", "Made-up Browser")
    pool = _Pool(conn)
    common = dict(bank_id="zzact", user_id="asha", role="ops_manager", session_id="s")
    await user_activity.record(pool, kind="PAGE_ENTER", page="/cts/vault", visit_id="v1", **common)
    await conn.execute("INSERT INTO platform.user_activity (bank_id,user_id,kind,page,visit_id,occurred_at) "
                       "VALUES ('zzact','asha','PAGE_LEAVE','/cts/vault','v1', now() + interval '90 seconds')")
    await user_activity.record(pool, kind="DOWNLOAD", page="/v1/x/csv", detail={"file": "x.csv"}, **common)
    await conn.execute("INSERT INTO platform.login_events (bank_id,bank_type,user_id,username,role,event_type) "
                       "VALUES ('zzact','SB','asha','asha','ops_manager','LOGIN_SUCCESS')")

    admin = UserContext(user_id="a", role=Role.BANK_IT_ADMIN, bank_id="zzact", bank_type=BankType.SB)
    today = dt.date.today()
    sql, args = rs.build_query(rs.REPORTS["user-activity"], admin, date_from=today - dt.timedelta(days=1),
                               date_to=today + dt.timedelta(days=1), settings=rs.Settings(), person="asha")
    rows = {r["event"]: dict(r) for r in await conn.fetch(sql, *args)}
    assert set(rows) == {"PAGE_ENTER", "DOWNLOAD", "LOGIN_SUCCESS"}     # leaving is shown on the visit, not on its own
    assert rows["PAGE_ENTER"]["seconds_on_page"] == 90 and rows["PAGE_ENTER"]["left_at"]
    assert (rows["DOWNLOAD"]["detail"], rows["DOWNLOAD"]["ip_address"], rows["DOWNLOAD"]["browser"]) == (
        "x.csv", "203.0.113.9", "Made-up Browser")
