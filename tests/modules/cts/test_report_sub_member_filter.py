"""The sub-member filter is offered only where every row of a report records a sub-member."""
from modules.cts import report_service as rs


def test_reports_that_can_be_narrowed_to_a_sub_member():
    assert {r for r, report in rs.REPORTS.items() if report.by_sub_member} == {
        "daily-clearing", "iet-compliance", "return-reasons", "review-productivity", "high-value", "pps-stop",
        "fraud-alteration", "recon-exceptions", "smb-activity"}
