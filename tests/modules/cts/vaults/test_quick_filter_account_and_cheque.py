"""The quick filter remembers account and cheque together: one account's stop must not catch another's cheque."""
from unittest.mock import AsyncMock

import pytest

from modules.cts.vaults.canceled_leaf_bloom import CanceledLeafBloom, leaf_item
from tests.modules.cts.vaults.test_canceled_leaf_bloom_fallback import PlainRedis


def test_the_item_depends_on_both_and_hides_the_account():
    item = leaf_item("12345678901", "000002")
    assert item == leaf_item(" 12345678901 ", "2")
    assert item != leaf_item("99999999999", "000002")
    assert item != leaf_item("12345678901", "000003")
    assert "12345678901" not in item


@pytest.mark.asyncio
async def test_a_stop_check_matches_only_the_stopped_account():
    from modules.cts.workflows.activities.stop_payment import StopPaymentActivityInput, check_stop_payment

    bloom = CanceledLeafBloom(PlainRedis(), "b1")
    await bloom.add_serial(leaf_item("111", "000002"))
    cbs = AsyncMock()
    cbs.check_stop_payment.return_value.is_stopped = False

    async def check(account):
        return await check_stop_payment(
            StopPaymentActivityInput(account_number=account, cheque_number="000002", bank_id="b1", instrument_id="i"),
            cbs, bloom)

    assert (await check("111")).outcome == "HUMAN_REVIEW"
    assert (await check("222")).outcome == "PROCEED"


@pytest.mark.asyncio
async def test_core_banking_changes_are_added_with_their_account():
    from modules.cts.workflows.delta_vault_sync_workflow import update_bloom_filter

    bloom = AsyncMock()
    result = await update_bloom_filter(
        "b1", [{"account_number": "111", "cheque_serial": "000002"}],
        [{"account_number": "222", "serial": "000003"}, {"serial": "000004"}], bloom)
    bloom.add_bulk.assert_awaited_once_with([leaf_item("111", "000002"), leaf_item("222", "000003")])
    assert result["serials_added"] == 2   # a record naming no account cannot be matched, so it is not added
