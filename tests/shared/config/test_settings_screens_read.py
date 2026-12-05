"""A setting a screen or route reads by its short name must be in what get_cts_config returns, or the bank's approved
value is silently ignored."""
from unittest.mock import AsyncMock

import pytest

from shared.config.config_service import _LAYER3_DEFAULTS, ConfigService

READ_BY_USER_MANAGEMENT_AND_REPORTS = [
    "allowed_email_domains", "activity_report_compliance_access", "outward_session_timezone",
    "report_near_miss_minutes", "human_review_fraud_threshold", "custody_branch_hold_days", "pps_mandatory_threshold"]


@pytest.mark.asyncio
async def test_the_banks_value_reaches_the_screens_that_read_it():
    service = ConfigService.__new__(ConfigService)
    service.get = AsyncMock(side_effect=lambda key: f"bank-set:{key}")
    found = await service.get_cts_config("kbl")
    missing = [n for n in READ_BY_USER_MANAGEMENT_AND_REPORTS if found.get(n) != f"bank-set:cts.{n}"]
    assert missing == []
    assert all(f"cts.{n}" in _LAYER3_DEFAULTS for n in READ_BY_USER_MANAGEMENT_AND_REPORTS)
