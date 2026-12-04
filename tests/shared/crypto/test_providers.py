"""Vault transit provider and the configuration that chooses it."""
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from shared.crypto.factory import build_cipher
from shared.crypto.providers import KeyServiceUnavailable, VaultTransitProvider


def _provider(handler):
    return VaultTransitProvider("https://vault.bank.internal:8200", "tok", "bk", transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 500, 503])
async def test_any_error_status_is_unavailable(status):
    with pytest.raises(KeyServiceUnavailable):
        await _provider(lambda r: httpx.Response(status, json={"errors": ["x"]})).wrap(b"k" * 32)


@pytest.mark.asyncio
async def test_connection_failure_is_unavailable_and_token_not_in_message():
    def boom(request): raise httpx.ConnectError("refused")
    with pytest.raises(KeyServiceUnavailable) as e:
        await _provider(boom).unwrap(b"vault:v1:abc")
    assert "tok" not in str(e.value)


def test_plain_http_refused_except_on_this_machine():
    with pytest.raises(ValueError):
        VaultTransitProvider("http://vault.bank.internal:8200", "tok", "bk")
    VaultTransitProvider("http://localhost:8200", "tok", "bk")


@pytest.mark.parametrize("name", ["../sys", "a/b", ""])
def test_key_name_cannot_change_the_request_path(name):
    with pytest.raises(ValueError):
        VaultTransitProvider("https://v:8200", "tok", name)


def _config(values, secrets):
    cfg = MagicMock()
    cfg.get = AsyncMock(side_effect=lambda k: values[k])
    cfg.get_secret = AsyncMock(side_effect=lambda k: secrets[k])
    return cfg


VALUES = {"security.encryption.key_provider": "bank_vault", "security.encryption.key_ref": "bk",
          "security.encryption.previous_keys": ["astra_default/astra-data"],
          "security.encryption.data_key_cache_seconds": 300, "security.encryption.data_key_max_uses": 1000}
SECRETS = {f"encryption.{p}.{k}": v for p in ("bank_vault", "astra_default")
           for k, v in (("vault_addr", f"https://{p}:8200"), ("vault_token", "t"))}


@pytest.mark.asyncio
async def test_factory_uses_bank_key_for_writes_and_keeps_previous_for_reads():
    cipher = await build_cipher(_config(VALUES, SECRETS))
    assert cipher.active_key_id == "bank_vault/bk"
    assert set(cipher.key_ids) == {"bank_vault/bk", "astra_default/astra-data"}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["bank_hsm", "something"])
async def test_unsupported_provider_is_refused_not_silently_replaced(provider):
    with pytest.raises(ValueError):
        await build_cipher(_config({**VALUES, "security.encryption.key_provider": provider}, SECRETS))


def test_defaults_exist_in_configuration():
    from shared.config.config_service import _LAYER3_DEFAULTS
    for key in VALUES:
        assert key in _LAYER3_DEFAULTS, key
    assert _LAYER3_DEFAULTS["security.encryption.key_provider"] == "astra_default"


@pytest.mark.asyncio
async def test_cipher_is_reused_until_the_chosen_key_changes():
    from shared.crypto.factory import get_cipher
    first = await get_cipher(_config(VALUES, SECRETS))
    assert await get_cipher(_config(VALUES, SECRETS)) is first          # keeps its data key cache
    changed = await get_cipher(_config({**VALUES, "security.encryption.key_ref": "bk2"}, SECRETS))
    assert changed is not first and changed.active_key_id == "bank_vault/bk2"


@pytest.mark.asyncio
async def test_rotated_service_token_is_picked_up():
    """Secrets rotate daily: a cipher built with the old token must not be kept."""
    from shared.crypto.factory import get_cipher
    first = await get_cipher(_config(VALUES, SECRETS))
    rotated = {**SECRETS, "encryption.bank_vault.vault_token": "new"}
    assert await get_cipher(_config(VALUES, rotated)) is not first
