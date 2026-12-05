"""Who sees which report, and how far: bank, sub-member, processing unit, branch, own rows."""
import datetime as dt

import pytest

from modules.cts import report_service as rs
from shared.auth.rbac import BankType, Role, UserContext

ALL_IDS = {"daily-clearing", "iet-compliance", "return-reasons", "review-productivity", "maker-checker", "high-value",
           "branch-scorecard", "pps-stop", "fraud-alteration", "recon-exceptions", "custody", "access-config", "smb-activity", "outward-carried-forward",
           "user-activity"}


def _user(role, bank_type=BankType.SB, bank="kbl", pus=(), branches=(), **kw):
    return UserContext(user_id="U1", role=role, bank_id=bank, bank_type=bank_type, pu_ids=list(pus),
                       branch_ids=list(branches), **kw)


def _ids(user):
    return {r.id for r in rs.reports_for(user)}


def test_there_are_fifteen_reports():
    assert set(rs.REPORTS) == ALL_IDS


@pytest.mark.parametrize("role,expected", [
    (Role.OPS_MANAGER, ALL_IDS - {"access-config", "user-activity"}),
    (Role.OPS_REVIEWER, {"review-productivity"}),
    (Role.FRAUD_ANALYST, {"fraud-alteration"}),
    (Role.BANK_IT_ADMIN, {"access-config", "user-activity"}),
    (Role.BRANCH_MANAGER, {"custody", "branch-scorecard", "outward-carried-forward"}),
    (Role.ML_ENGINEER, set()),
    (Role.COMPLIANCE_OFFICER, {"iet-compliance", "return-reasons", "high-value", "maker-checker", "access-config"}),
])
def test_each_role_sees_only_its_reports(role, expected):
    assert _ids(_user(role)) == expected


def test_sub_member_users_never_get_sponsor_reports():
    got = _ids(_user(Role.SMB_ADMIN, BankType.SMB, bank="smb-a"))
    assert got == {"daily-clearing", "iet-compliance", "return-reasons", "high-value", "smb-activity"}
    assert _ids(_user(Role.OPS_MANAGER, BankType.SMB, bank="smb-a")) <= got


def test_examiner_needs_a_live_engagement():
    assert _ids(_user(Role.RBI_EXAMINER)) == set()
    live = _user(Role.RBI_EXAMINER, engagement_expires_at=4_000_000_000,
                 engagement_date_from="2026-11-01", engagement_date_to="2026-11-30")
    assert _ids(live) == {"maker-checker", "access-config"}
    assert rs.clamp_dates(live, dt.date(2026, 1, 1), dt.date(2026, 12, 31)) == (dt.date(2026, 11, 1), dt.date(2026, 11, 30))


def _query(user, report="daily-clearing", sponsor=None, **filters):
    return rs.build_query(rs.REPORTS[report], user, date_from=dt.date(2026, 11, 1), date_to=dt.date(2026, 11, 30),
                          settings=rs.Settings(), sponsor_bank_id=sponsor, **filters)


def test_central_staff_are_limited_to_their_bank_only():
    sql, args = _query(_user(Role.OPS_MANAGER))
    assert args[0] == "kbl" and "scoped.pu_id = ANY" not in sql and "scoped.branch_id = ANY" not in sql


def test_unit_and_branch_limits_both_apply_and_filters_only_narrow():
    sql, args = _query(_user(Role.OPS_MANAGER, pus=["PU1"], branches=["B1"]), pu="PU2", branch="B9")
    assert sql.count("scoped.pu_id = ") == 2 and sql.count("scoped.branch_id = ") == 2     # scope AND filter
    assert ["PU1"] in args and ["B1"] in args and "PU2" in args and "B9" in args


def test_all_in_unit_list_means_no_unit_limit():
    sql, _ = _query(_user(Role.OPS_MANAGER, pus=["ALL"]))
    assert "scoped.pu_id = ANY" not in sql


def test_branch_manager_without_a_branch_sees_nothing():
    _, args = _query(_user(Role.BRANCH_MANAGER), report="custody")
    assert [] in args


def test_sub_member_is_held_to_its_own_rows_under_the_sponsor():
    user = _user(Role.SMB_ADMIN, BankType.SMB, bank="smb-a")
    sql, args = _query(user, sponsor="kbl", smb="smb-b")
    assert args[0] == "kbl" and "scoped.smb_id = " in sql and "smb-a" in args and "smb-b" not in args


def test_reviewer_sees_only_their_own_productivity():
    sql, args = _query(_user(Role.OPS_REVIEWER), report="review-productivity")
    assert "scoped.reviewer = " in sql and "U1" in args


def test_restricted_users_get_nothing_from_a_bank_wide_report():
    user = _user(Role.COMPLIANCE_OFFICER, branches=["B1"])
    sql, args = _query(user, report="access-config")
    assert "scoped.branch_id = ANY" in sql          # those rows carry no branch, so none match


@pytest.mark.parametrize("report_id", sorted(ALL_IDS))
def test_no_report_returns_names_or_full_account_numbers(report_id):
    sql, args = _query(_user(Role.OPS_MANAGER), report=report_id)
    low = sql.lower()
    for forbidden in ("_name_enc", "holder_name", "payee_display", "account_enc", "select *", "account_number,"):
        assert forbidden not in low
    assert max(int(n) for n in __import__("re").findall(r"\$(\d+)", sql)) == len(args)


def test_csv_cannot_run_as_a_spreadsheet_formula():
    assert rs.to_csv(["a"], [["=1+1"], [None]], not_recorded="n/r").splitlines()[1:] == ["\"'=1+1\"", '"n/r"']


def test_day_boundaries_are_worked_out_in_the_banks_time_zone():
    """The database is not asked to know time zone names (the local YugabyteDB does not)."""
    sql, args = _query(_user(Role.OPS_MANAGER))
    assert "AT TIME ZONE" not in sql
    stamps = [a for a in args if isinstance(a, dt.datetime)]
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    assert stamps == [dt.datetime(2026, 11, 1, tzinfo=ist), dt.datetime(2026, 12, 1, tzinfo=ist)]
