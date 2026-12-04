"""Inward API: drawee name (from CBS, encrypted at rest) decrypted and attached to queue / decision rows."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.api.routers import cts_inward
from apps.api.routers.cts_inward import DecisionLogItem, QueueItem, _fetch_drawee_names
from shared.crypto.envelope import EnvelopeCipher, FieldContext
from shared.utils.instrument_uuid import to_instrument_uuid
from tests.shared.crypto.test_envelope import FakeProvider

PROVIDER = FakeProvider()
CIPHER = EnvelopeCipher({"a/k": PROVIDER}, "a/k")


async def _row(instrument_id, name):
    key = to_instrument_uuid("kbl", instrument_id)
    ctx = FieldContext(bank_id="kbl", table="cts.inward_drawee_name", column="drawee_name", record_id=str(key))
    return {"instrument_id": key, "drawee_name_enc": await CIPHER.encrypt(name.encode(), ctx)}


def _pool(rows):
    conn = MagicMock()
    conn.fetch = AsyncMock(return_value=rows)
    pool = MagicMock()
    acq = MagicMock()
    acq.__aenter__ = AsyncMock(return_value=conn)
    acq.__aexit__ = AsyncMock(return_value=False)
    pool.acquire = MagicMock(return_value=acq)
    return pool, conn


@pytest.fixture(autouse=True)
def _cipher(monkeypatch):
    PROVIDER.down = False
    get = AsyncMock(return_value=CIPHER)
    monkeypatch.setattr(cts_inward, "get_cipher", get)
    return get


@pytest.mark.asyncio
async def test_names_are_decrypted_for_the_screen_and_always_bank_scoped():
    pool, conn = _pool([await _row("IW-1", "JAGADISH.V")])
    assert await _fetch_drawee_names(pool, "kbl", ["IW-1", "IW-2"]) == {"IW-1": "JAGADISH.V"}
    assert conn.fetch.await_args.args[1] == "kbl"


@pytest.mark.asyncio
async def test_one_unreadable_row_does_not_hide_the_others():
    bad = {**await _row("IW-2", "X"), "drawee_name_enc": b"not encrypted"}
    pool, _ = _pool([bad, await _row("IW-1", "JAGADISH.V")])
    assert await _fetch_drawee_names(pool, "kbl", ["IW-1", "IW-2"]) == {"IW-1": "JAGADISH.V"}


@pytest.mark.asyncio
async def test_no_cipher_shows_no_names_and_does_not_query(_cipher):
    _cipher.side_effect = RuntimeError("vault down")
    pool, conn = _pool([])
    assert await _fetch_drawee_names(pool, "kbl", ["IW-1"]) == {}
    conn.fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_pool_or_no_ids_returns_empty_without_querying():
    assert await _fetch_drawee_names(None, "kbl", ["IW-1"]) == {}
    pool, conn = _pool([])
    assert await _fetch_drawee_names(pool, "kbl", []) == {}
    conn.fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_db_error_degrades_to_empty():
    pool, conn = _pool([])
    conn.fetch = AsyncMock(side_effect=RuntimeError("db down"))
    assert await _fetch_drawee_names(pool, "kbl", ["IW-1"]) == {}


def test_response_models_carry_optional_drawee_name():
    assert QueueItem.model_fields["drawee_name"].default is None
    assert DecisionLogItem.model_fields["drawee_name"].default is None
