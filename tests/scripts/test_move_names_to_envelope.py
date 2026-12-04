"""Moves stored names from the old column encryption to the envelope format, verifying before replacing."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from scripts.move_names_to_envelope import move_names
from shared.crypto.envelope import EnvelopeCipher
from tests.shared.crypto.test_envelope import FakeProvider


def _conn(rows):
    conn = MagicMock()
    conn.execute = AsyncMock()
    conn.fetch = AsyncMock(side_effect=lambda sql, *a: rows if "inward" in sql else [])
    return conn


def _updates(conn):
    return [c for c in conn.execute.await_args_list if c.args[0].startswith("UPDATE")]


@pytest.mark.asyncio
async def test_converts_old_rows_after_backup_and_skips_converted_ones():
    cipher = EnvelopeCipher({"a/k": FakeProvider()}, "a/k")
    done = b"AE\x01already"
    conn = _conn([{"instrument_id": "i1", "stored": b"pgp", "name": "RAVI"},
                  {"instrument_id": "i2", "stored": done, "name": None}])
    assert await move_names(conn, "kbl", "k1", cipher) == (1, 0)
    assert any("CREATE TABLE IF NOT EXISTS" in c.args[0] for c in conn.execute.await_args_list)
    (update,) = _updates(conn)
    assert update.args[1] == "kbl" and update.args[2] == "i1" and b"RAVI" not in update.args[3]


@pytest.mark.asyncio
async def test_row_that_does_not_verify_is_left_untouched():
    cipher = EnvelopeCipher({"a/k": FakeProvider()}, "a/k")
    cipher.decrypt = AsyncMock(return_value=b"something else")
    conn = _conn([{"instrument_id": "i1", "stored": b"pgp", "name": "RAVI"}])
    assert await move_names(conn, "kbl", "k1", cipher) == (0, 1)
    assert _updates(conn) == []
