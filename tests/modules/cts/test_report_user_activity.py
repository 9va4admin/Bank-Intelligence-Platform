"""The user activity report: who may open it, newest first, no unit columns, narrowed to one user."""
import datetime as dt

from modules.cts import report_service as rs
from shared.auth.rbac import BankType, Role, UserContext


def _user(role):
    return UserContext(user_id="U1", role=role, bank_id="kbl", bank_type=BankType.SB)


def _ids(role, **kw):
    return {r.id for r in rs.reports_for(_user(role), **kw)}


def test_the_it_admin_always_sees_it_and_compliance_only_when_the_bank_allows():
    assert "user-activity" in _ids(Role.BANK_IT_ADMIN)
    assert "user-activity" not in _ids(Role.COMPLIANCE_OFFICER)
    assert "user-activity" in _ids(Role.COMPLIANCE_OFFICER, activity_for_compliance=True)
    for role in (Role.OPS_MANAGER, Role.OPS_REVIEWER, Role.RBI_EXAMINER, Role.BRANCH_MANAGER):
        assert "user-activity" not in _ids(role, activity_for_compliance=True)


def test_it_lists_newest_first_without_unit_columns_and_can_be_narrowed_to_one_user():
    report = rs.REPORTS["user-activity"]
    assert [f for f, _ in report.columns][:3] == ["at_time", "user_name", "role"]
    sql, args = rs.build_query(report, _user(Role.BANK_IT_ADMIN), date_from=dt.date(2026, 12, 1),
                               date_to=dt.date(2026, 12, 5), settings=rs.Settings(), person="asha")
    assert "AS processing_unit" not in sql and "ORDER BY 1 DESC" in sql
    assert "asha" in args and report.by_user and not report.by_sub_member
