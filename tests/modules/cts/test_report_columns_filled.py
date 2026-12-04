"""Columns that used to be blank: each is now derived from something the platform records."""
import datetime as dt

from modules.cts import report_service as rs
from shared.auth.rbac import BankType, Role, UserContext

_USER = UserContext(user_id="m", role=Role.OPS_MANAGER, bank_id="kbl", bank_type=BankType.SB)


def _sql(report):
    return rs.REPORTS[report].sql


def _args(report, **settings):
    return rs.build_query(rs.REPORTS[report], _USER, date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 1, 2),
                          settings=rs.Settings(**settings))[1]


def test_no_report_column_is_left_as_a_permanent_blank():
    for report in ("branch-scorecard", "pps-stop", "fraud-alteration", "return-reasons", "review-productivity"):
        assert "NULL::bigint AS" not in _sql(report) and "NULL::text AS customer_fault" not in _sql(report), report


def test_customer_fault_follows_the_products_return_code_list():
    assert rs.REVIEW_REASON_FAULT == {
        "FUNDS_INSUFFICIENT": "YES", "ACCOUNT_CLOSED": "YES", "STOP_PAYMENT": "YES", "SIGNATURE_DIFFER": "YES",
        "ALTERATION": "YES", "AMOUNT_MISMATCH": "YES", "ACCOUNT_FROZEN": "NO", "STALE_CHEQUE": "NO"}


def test_both_kinds_of_override_are_counted():
    fields = [f for f, _ in rs.REPORTS["review-productivity"].columns]
    assert {"overrode_maker", "overrode_system"} <= set(fields) and "overrides" not in fields


def test_a_flag_is_confirmed_only_by_a_return_for_alteration_or_signature():
    sql = _sql("fraud-alteration")
    assert "'ALTERATION', 'SIGNATURE_DIFFER'" in sql and "ci.final_decision = 'CONFIRM'" in sql


def test_positive_pay_uses_the_banks_threshold_in_paise():
    assert 12_345_600 in _args("pps-stop", pps_min_amount=123456.0)


def test_cut_off_miss_uses_the_banks_last_cut_off_and_time_zone():
    args = _args("branch-scorecard", cutoffs=("11:00", "15:30"), timezone="Asia/Kolkata")
    assert 15 * 60 + 30 in args and 330 in args
