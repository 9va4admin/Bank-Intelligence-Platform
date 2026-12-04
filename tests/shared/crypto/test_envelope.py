"""Envelope encryption: data key encrypts data, the bank-chosen master key wraps the data key."""
import base64
import os

import pytest

from shared.crypto.envelope import DecryptionError, EnvelopeCipher, FieldContext, key_id_of
from shared.crypto.providers import KeyServiceUnavailable

CTX = FieldContext(bank_id="kbl", table="cts.inward_drawee_name", column="drawee_name", record_id="r1")


class FakeProvider:
    """In-memory stand-in with Vault's behaviour: versioned master key, wrapped keys name their version."""
    def __init__(self):
        self.version, self.down, self.wraps, self.unwraps = 1, False, 0, 0

    async def wrap(self, dek: bytes):
        self._up(); self.wraps += 1
        return self.version, f"v{self.version}:".encode() + base64.b64encode(dek)

    async def unwrap(self, wrapped: bytes):
        self._up(); self.unwraps += 1
        return base64.b64decode(wrapped.split(b":", 1)[1])

    async def latest_version(self):
        self._up(); return self.version

    def _up(self):
        if self.down:
            raise KeyServiceUnavailable("down")


class Clock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now


def _cipher(providers=None, active="astra_default/k1", **kw):
    providers = providers or {"astra_default/k1": FakeProvider()}
    return EnvelopeCipher(providers, active, **kw), providers


@pytest.mark.asyncio
async def test_round_trip_and_plaintext_absent_from_stored_value():
    cipher, _ = _cipher()
    blob = await cipher.encrypt("JAGADISH.V".encode(), CTX)
    assert b"JAGADISH" not in blob
    assert await cipher.decrypt(blob, CTX) == b"JAGADISH.V"
    assert key_id_of(blob) == ("astra_default/k1", 1)


@pytest.mark.asyncio
async def test_same_value_encrypts_differently_each_time():
    cipher, _ = _cipher()
    assert await cipher.encrypt(b"x", CTX) != await cipher.encrypt(b"x", CTX)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["bank_id", "table", "column", "record_id"])
async def test_value_cannot_be_moved_to_another_place(field):
    cipher, _ = _cipher()
    blob = await cipher.encrypt(b"x", CTX)
    with pytest.raises(DecryptionError):
        await cipher.decrypt(blob, CTX.model_copy(update={field: "other"}))


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [b"", b"plain text", None])
async def test_garbage_is_refused_never_returned_as_is(bad):
    cipher, _ = _cipher()
    with pytest.raises(DecryptionError):
        await cipher.decrypt(bad, CTX)


@pytest.mark.asyncio
async def test_tampering_is_detected():
    cipher, _ = _cipher()
    blob = bytearray(await cipher.encrypt(b"x", CTX))
    blob[-1] ^= 1
    with pytest.raises(DecryptionError):
        await cipher.decrypt(bytes(blob), CTX)


@pytest.mark.asyncio
async def test_data_key_is_cached_then_renewed_by_age_and_use_count():
    clock = Clock()
    cipher, providers = _cipher(cache_ttl_seconds=60, max_uses=3, clock=clock)
    p = providers["astra_default/k1"]
    for _ in range(3):
        await cipher.encrypt(b"x", CTX)
    assert p.wraps == 1
    await cipher.encrypt(b"x", CTX)
    assert p.wraps == 2                       # use limit
    clock.now = 61
    await cipher.encrypt(b"x", CTX)
    assert p.wraps == 3                       # age limit


@pytest.mark.asyncio
async def test_short_outage_uses_cached_key_long_outage_fails_closed():
    clock = Clock()
    cipher, providers = _cipher(cache_ttl_seconds=60, clock=clock)
    blob = await cipher.encrypt(b"x", CTX)
    await cipher.decrypt(blob, CTX)
    providers["astra_default/k1"].down = True
    assert await cipher.decrypt(blob, CTX) == b"x"
    assert await cipher.decrypt(await cipher.encrypt(b"y", CTX), CTX) == b"y"
    clock.now = 61
    with pytest.raises(KeyServiceUnavailable):
        await cipher.encrypt(b"x", CTX)
    with pytest.raises(KeyServiceUnavailable):
        await cipher.decrypt(blob, CTX)


@pytest.mark.asyncio
async def test_takeover_by_bank_key_reads_old_writes_new_and_converts():
    ours, theirs = FakeProvider(), FakeProvider()
    before, _ = _cipher({"astra_default/k1": ours})
    old = await before.encrypt(b"x", CTX)
    after, _ = _cipher({"astra_default/k1": ours, "bank_vault/bk": theirs}, active="bank_vault/bk")
    assert await after.decrypt(old, CTX) == b"x"
    assert await after.needs_reencrypt(old) is True
    new = await after.reencrypt(old, CTX)
    assert key_id_of(new)[0] == "bank_vault/bk" and await after.needs_reencrypt(new) is False
    only_bank, _ = _cipher({"bank_vault/bk": theirs}, active="bank_vault/bk")
    assert await only_bank.decrypt(new, CTX) == b"x"
    with pytest.raises(DecryptionError):
        await only_bank.decrypt(old, CTX)     # retired key: refused, not guessed


@pytest.mark.asyncio
async def test_rotation_of_the_master_key_marks_old_values():
    cipher, providers = _cipher()
    old = await cipher.encrypt(b"x", CTX)
    providers["astra_default/k1"].version = 2
    assert await cipher.needs_reencrypt(old) is True


@pytest.mark.asyncio
async def test_key_check_compares_a_round_trip():
    cipher, providers = _cipher()
    await cipher.check_key("astra_default/k1")

    async def wrong(_): return b"0" * 32
    providers["astra_default/k1"].unwrap = wrong
    with pytest.raises(DecryptionError):
        await cipher.check_key("astra_default/k1")


def test_active_key_must_be_one_of_the_providers():
    with pytest.raises(ValueError):
        EnvelopeCipher({}, "astra_default/k1")
