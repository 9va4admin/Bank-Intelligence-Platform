"""The vault misses list on the real database (rolled back): its table did not exist, so it was always empty."""
import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from apps.api.routers import cts_vault_ops
from modules.cts import vault_misses
from tests.integration.test_sign_in_records_live import _Pool, conn, pytestmark  # noqa: F401


class _Db(_Pool):
    async def fetch(self, *args):
        return await self.conn.fetch(*args)


@pytest.mark.asyncio
async def test_a_recorded_miss_is_listed_once_with_only_the_last_four_digits(conn):  # noqa: F811
    pool = _Db(conn)
    for _ in range(2):      # an activity retry must not list the cheque twice
        await vault_misses.record(pool, bank_id="zzmiss", instrument_id="INST-1", account_number="123456789012",
                                  vault_type="SIGNATURE", reason="NO_SIGNATURE_IN_VAULT", routed_to="HUMAN_REVIEW")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool_cts=pool)))
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    found = await cts_vault_ops.get_vault_misses(request, ctx=SimpleNamespace(bank_id="zzmiss"), date=today, limit=50)
    assert [(m.instrument_id, m.account_last4, m.vault_type, m.miss_reason, m.routed_to) for m in found.misses] == [
        ("INST-1", "9012", "SIGNATURE", "NO_SIGNATURE_IN_VAULT", "HUMAN_REVIEW")]
    assert "123456789012" not in str(await conn.fetch("SELECT * FROM cts.vault_miss_events WHERE bank_id='zzmiss'"))
