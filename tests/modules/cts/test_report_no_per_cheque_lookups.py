"""Reports that read every cheque must not run a lookup per cheque (69 seconds for 20,000 cheques when they did)."""
import pytest

from modules.cts import report_service as rs


@pytest.mark.parametrize("report", ["daily-clearing", "iet-compliance", "return-reasons", "high-value"])
def test_system_decisions_and_reviews_are_joined_once_not_looked_up_per_cheque(report):
    sql = rs.REPORTS[report].sql
    assert "a.instrument_id = ci.instrument_id" not in sql and "r.instrument_id = ci.instrument_id" not in sql
    assert "d.instrument_id = ci.instrument_id" in sql or report == "custody"


@pytest.mark.parametrize("report", ["review-productivity", "maker-checker", "fraud-alteration", "custody"])
def test_review_and_custody_reports_do_not_look_rows_up_one_at_a_time(report):
    sql = rs.REPORTS[report].sql
    assert "LATERAL (SELECT a." not in sql and "LATERAL (SELECT r." not in sql and "LATERAL (SELECT d." not in sql
    assert "LEFT JOIN cts.instrument_custody c" not in sql
