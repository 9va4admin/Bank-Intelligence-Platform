"""record_drawee_name — inward Drawee Name from the account-number lookup in CBS.

Decision (2026-10-13, bank owner): the drawee name is stored as plain text — it is the
operational identifier the reviewer needs, and is exempt from column encryption/masking.
It is still never returned to the workflow (kept out of Temporal history), and a failed
lookup must never change the cheque decision.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from shared.crypto.envelope import EnvelopeCipher, FieldContext
from tests.shared.crypto.test_envelope import FakeProvider

from modules.cts.workflows.activities.drawee_name import (
    DraweeNameInput, record_drawee_name,
)
from shared.cbs_connector.base import AccountInfo, AccountStatus
from shared.cbs_connector.exceptions import AccountNotFoundError, CBSUnavailableError

_INP = DraweeNameInput(account_number="7001000024", bank_id="kbl", instrument_id="IW-kbl-1")


_PROVIDER = FakeProvider()


def _cipher():
    return EnvelopeCipher({"a/k": _PROVIDER}, "a/k")


async def _decrypt(blob, table, column, record_id):
    ctx = FieldContext(bank_id="kbl", table=table, column=column, record_id=record_id)
    return (await _cipher().decrypt(blob, ctx)).decode()


def _info(name):
    return AccountInfo(account_number_hash="h", account_number_last4="0024",
                       status=AccountStatus.ACTIVE, bank_id="kbl", holder_name=name)


def _conn():
    c = MagicMock()
    c.execute = AsyncMock()
    return c


def _cbs(name=None, exc=None):
    cbs = MagicMock()
    cbs.get_account_info = AsyncMock(return_value=_info(name), side_effect=exc)
    return cbs


class TestAccountInfoHolderName:
    def test_holder_name_is_optional_and_defaults_to_none(self):
        info = AccountInfo(account_number_hash="h", account_number_last4="0024",
                           status=AccountStatus.ACTIVE, bank_id="kbl")
        assert info.holder_name is None


class TestRecordDraweeName:
    @pytest.mark.asyncio
    async def test_name_is_stored_and_result_does_not_carry_it(self):
        conn = _conn()
        res = await record_drawee_name(_INP, cbs_connector=_cbs("JAGADISH.V"), db_conn=conn, cipher=_cipher())
        assert res.stored is True
        assert "JAGADISH" not in repr(res)          # stays out of Temporal history
        assert "JAGADISH.V" not in conn.execute.await_args.args

    @pytest.mark.asyncio
    async def test_raw_account_number_is_never_written(self):
        conn = _conn()
        await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn, cipher=_cipher())
        assert "7001000024" not in conn.execute.await_args.args

    @pytest.mark.asyncio
    async def test_no_holder_name_in_cbs_stores_nothing(self):
        conn = _conn()
        res = await record_drawee_name(_INP, cbs_connector=_cbs(None), db_conn=conn, cipher=_cipher())
        assert res.stored is False and res.reason == "NO_NAME"
        assert not any("drawee_name_enc" in c.args[0] for c in conn.execute.await_args_list)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("exc,reason", [
        (CBSUnavailableError("down"), "CBS_UNAVAILABLE"),
        (AccountNotFoundError("0024"), "ACCOUNT_NOT_FOUND"),
        (RuntimeError("boom"), "CBS_UNAVAILABLE"),
    ])
    async def test_cbs_failure_degrades_never_raises(self, exc, reason):
        res = await record_drawee_name(_INP, cbs_connector=_cbs(exc=exc), db_conn=_conn(), cipher=_cipher())
        assert res.stored is False and res.reason == reason

    @pytest.mark.asyncio
    async def test_no_db_connection_degrades(self):
        res = await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=None, cipher=_cipher())
        assert res.stored is False and res.reason == "DB_UNAVAILABLE"

    @pytest.mark.asyncio
    async def test_db_write_failure_degrades(self):
        conn = _conn()
        conn.execute = AsyncMock(side_effect=RuntimeError("db down"))
        res = await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn, cipher=_cipher())
        assert res.stored is False and res.reason == "DB_ERROR"

    @pytest.mark.asyncio
    async def test_idempotent_upsert_on_retry(self):
        conn = _conn()
        await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn, cipher=_cipher())
        assert "ON CONFLICT" in conn.execute.await_args.args[0]


class TestRecordPayeeName:
    """Outward: Payee Name = account holder of the deposit-slip account, per CBS (same rules)."""

    @pytest.mark.asyncio
    async def test_payee_name_stored_in_outward_table_keyed_by_text_instrument_id(self):
        from modules.cts.workflows.activities.drawee_name import PayeeNameInput, record_payee_name
        conn = _conn()
        res = await record_payee_name(
            PayeeNameInput(payee_account_number="7002000787", bank_id="kbl", instrument_id="OUT-1"),
            cbs_connector=_cbs("SRI KRISHNA AGENCY"), db_conn=conn, cipher=_cipher())
        assert res.stored is True and "KRISHNA" not in repr(res)
        sql, *args = conn.execute.await_args.args
        assert "cts.outward_payee_name" in sql and "ON CONFLICT" in sql
        assert args[:2] == ["kbl", "OUT-1"] and b"KRISHNA" not in args[2]
        assert "payee_name_enc" in sql
        assert await _decrypt(args[2], "cts.outward_payee_name", "payee_name", "OUT-1") == "SRI KRISHNA AGENCY"

    @pytest.mark.asyncio
    async def test_payee_lookup_failure_degrades(self):
        from modules.cts.workflows.activities.drawee_name import PayeeNameInput, record_payee_name
        res = await record_payee_name(
            PayeeNameInput(payee_account_number="7002000787", bank_id="kbl", instrument_id="OUT-1"),
            cbs_connector=_cbs(exc=CBSUnavailableError("down")), db_conn=_conn(), cipher=_cipher())
        assert res.stored is False and res.reason == "CBS_UNAVAILABLE"


class TestNamesAreEncryptedAtRest:
    @pytest.mark.asyncio
    async def test_drawee_name_is_encrypted_before_it_reaches_the_database(self):
        conn = _conn()
        await record_drawee_name(_INP, cbs_connector=_cbs("JAGADISH.V"), db_conn=conn, cipher=_cipher())
        sql, bank, key, blob = conn.execute.await_args.args
        assert "drawee_name_enc" in sql and "pgp_" not in sql and b"JAGADISH" not in blob
        assert await _decrypt(blob, "cts.inward_drawee_name", "drawee_name", str(key)) == "JAGADISH.V"

    @pytest.mark.asyncio
    async def test_without_a_cipher_nothing_is_stored_never_plain_text(self):
        conn = _conn()
        res = await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn, cipher=None)
        assert res.stored is False and res.reason == "KEY_UNAVAILABLE"
        conn.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_key_service_down_stores_nothing(self):
        provider = FakeProvider(); provider.down = True
        conn = _conn()
        res = await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn,
                                       cipher=EnvelopeCipher({"a/k": provider}, "a/k"))
        assert res.stored is False and res.reason == "KEY_UNAVAILABLE"
        conn.execute.assert_not_awaited()


class TestAccountNumberKeptForTheReviewer:
    @pytest.mark.asyncio
    async def test_stored_encrypted_even_when_cbs_is_down(self):
        conn = _conn()
        await record_drawee_name(_INP, cbs_connector=_cbs(exc=CBSUnavailableError("down")), db_conn=conn, cipher=_cipher())
        sql, bank, instrument_id, blob = conn.execute.await_args.args
        assert "cts.instrument_account" in sql and "ON CONFLICT" in sql
        assert (bank, instrument_id) == ("kbl", _INP.instrument_id) and _INP.account_number.encode() not in blob
        assert await _decrypt(blob, "cts.instrument_account", "account_number", instrument_id) == _INP.account_number

    @pytest.mark.asyncio
    async def test_no_cipher_stores_no_account_number(self):
        conn = _conn()
        await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn, cipher=None)
        conn.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_account_write_failure_does_not_stop_the_name_lookup(self):
        conn = _conn()
        conn.execute = AsyncMock(side_effect=[RuntimeError("no table"), None])
        res = await record_drawee_name(_INP, cbs_connector=_cbs("X"), db_conn=conn, cipher=_cipher())
        assert res.stored is True
