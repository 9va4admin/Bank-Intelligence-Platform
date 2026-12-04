"""Envelope encryption against a real Vault transit engine (local dev container).
Uses its own temporary mount, removed afterwards. Skipped when no Vault is reachable."""
import os
import uuid

import httpx
import pytest

from shared.crypto.envelope import EnvelopeCipher, FieldContext, key_id_of
from shared.crypto.providers import KeyServiceUnavailable, VaultTransitProvider

ADDR = os.environ.get("ASTRA_TEST_VAULT_ADDR", "")
TOKEN = os.environ.get("ASTRA_TEST_VAULT_TOKEN", "")
CTX = FieldContext(bank_id="kbl", table="t", column="c", record_id="1")


@pytest.fixture
def mount():
    if not ADDR or not TOKEN:
        pytest.skip("ASTRA_TEST_VAULT_ADDR / ASTRA_TEST_VAULT_TOKEN not set")
    name = f"astra-test-{uuid.uuid4().hex[:8]}"
    with httpx.Client(base_url=ADDR, headers={"X-Vault-Token": TOKEN}, timeout=10) as c:
        c.post(f"/v1/sys/mounts/{name}", json={"type": "transit"}).raise_for_status()
        for key in ("ours", "bank"):
            c.post(f"/v1/{name}/keys/{key}").raise_for_status()
        yield name, c
        c.delete(f"/v1/sys/mounts/{name}")


def _p(mount, key, addr=None):
    return VaultTransitProvider(addr or ADDR, TOKEN, key, mount=mount)


@pytest.mark.asyncio
async def test_round_trip_rotation_takeover_and_outage(mount):
    name, admin = mount
    ours = EnvelopeCipher({"astra_default/ours": _p(name, "ours")}, "astra_default/ours")
    await ours.check_key("astra_default/ours")
    v1 = await ours.encrypt(b"1234567890123456", CTX)
    assert b"1234567890123456" not in v1
    assert await ours.decrypt(v1, CTX) == b"1234567890123456"

    admin.post(f"/v1/{name}/keys/ours/rotate").raise_for_status()
    fresh = EnvelopeCipher({"astra_default/ours": _p(name, "ours")}, "astra_default/ours")
    assert await fresh.needs_reencrypt(v1) is True
    v2 = await fresh.reencrypt(v1, CTX)
    assert key_id_of(v2) == ("astra_default/ours", 2)
    assert await fresh.decrypt(v1, CTX) == b"1234567890123456"      # old version still readable

    both = EnvelopeCipher({"astra_default/ours": _p(name, "ours"), "bank_vault/bank": _p(name, "bank")},
                          "bank_vault/bank")
    v3 = await both.reencrypt(v2, CTX)
    bank_only = EnvelopeCipher({"bank_vault/bank": _p(name, "bank")}, "bank_vault/bank")
    assert await bank_only.decrypt(v3, CTX) == b"1234567890123456"

    dead = EnvelopeCipher({"bank_vault/bank": _p(name, "bank", "http://127.0.0.1:9")}, "bank_vault/bank")
    with pytest.raises(KeyServiceUnavailable):
        await dead.encrypt(b"x", CTX)
    with pytest.raises(KeyServiceUnavailable):
        await dead.decrypt(v3, CTX)
