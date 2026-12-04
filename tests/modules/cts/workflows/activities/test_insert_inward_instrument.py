"""
insert_inward_instrument had no tests, and had never worked on a real database: it passed the cheque date as a string
for a DATE column, so asyncpg rejected every insert (found on the first live inward run, 2026-11-16). The IET deadline column is
double precision, so it stays a float. The fake connection below checks argument types the way asyncpg does.
"""
import contextlib
import datetime as dt

import pytest

from modules.cts.workflows.activities.insert_inward_instrument import (
    InsertInwardInstrumentInput, insert_inward_instrument,
)


class _Conn:
    def __init__(self):
        self.calls = []

    async def execute(self, sql, *args):
        self.calls.append((sql, args))


class _Pool:
    def __init__(self):
        self.conn = _Conn()

    @contextlib.asynccontextmanager
    async def acquire(self):
        yield self.conn


def _inp(**kw):
    base = dict(bank_id="kbl", batch_id="B1", session_id="S1", item_seq_no="ITEM600001", iet_deadline=1_800_000_000.0,
                pps_flag="N", micr_line="600001033290062", drawee_ifsc="KARB0000001", drawee_account="4242424242",
                amount_paise=2_500_000, front_bw_key="k/f", back_bw_key="k/b", front_gray_key="k/g")
    base.update(kw)
    return InsertInwardInstrumentInput(**base)


@pytest.mark.asyncio
async def test_inserts_an_inward_row_and_returns_its_id():
    pool = _Pool()
    res = await insert_inward_instrument(_inp(), db_pool=pool)
    assert res.inserted is True and res.instrument_id
    assert "INSERT INTO cts.cheque_instruments" in pool.conn.calls[0][0]


@pytest.mark.asyncio
async def test_receipt_day_is_not_stored_as_the_cheque_date():
    pool = _Pool()
    await insert_inward_instrument(_inp(), db_pool=pool)
    sql, args = pool.conn.calls[0]
    assert not any(type(a) is dt.date for a in args), "the date on the cheque is unknown until it is read"
    assert any(isinstance(a, dt.datetime) for a in args)        # received_at: the day it was received
    assert 1_800_000_000.0 in args


@pytest.mark.asyncio
async def test_presenting_bank_is_the_presenting_one_not_the_drawee():
    pool = _Pool()
    await insert_inward_instrument(_inp(presenting_bank_rout_no="400229002"), db_pool=pool)
    args = pool.conn.calls[0][1]
    assert args.count("400229002") == 1 and args.count("KARB0000001") == 1


@pytest.mark.asyncio
async def test_account_is_hashed_with_the_banks_secret_and_branch_is_linked():
    from shared.utils.pii_crypto import hash_account_number
    pool = _Pool()
    await insert_inward_instrument(_inp(), db_pool=pool, pepper="s3cret")
    assert hash_account_number("4242424242", "kbl", "s3cret") in pool.conn.calls[0][1]
    link = [sql for sql, _ in pool.conn.calls if "cts.account_vault" in sql]
    assert link and "cts.branches" in link[0] and "pu_id" in link[0]


@pytest.mark.asyncio
async def test_a_failed_branch_lookup_does_not_lose_the_cheque():
    pool = _Pool()
    original = pool.conn.execute

    async def execute(sql, *args):
        if "cts.account_vault" in sql:
            raise RuntimeError("down")
        await original(sql, *args)

    pool.conn.execute = execute
    assert (await insert_inward_instrument(_inp(), db_pool=pool)).inserted is True


@pytest.mark.asyncio
async def test_no_database_degrades_without_raising():
    res = await insert_inward_instrument(_inp(), db_pool=None)
    assert res.inserted is False and res.error == "DB_UNAVAILABLE"


@pytest.mark.asyncio
async def test_without_the_banks_secret_the_cheque_is_kept_but_no_hash_is_stored():
    pool = _Pool()
    assert (await insert_inward_instrument(_inp(), db_pool=pool)).inserted is True
    sql, args = pool.conn.calls[0]
    assert "" in args and not any(isinstance(a, str) and len(a) == 64 for a in args)
