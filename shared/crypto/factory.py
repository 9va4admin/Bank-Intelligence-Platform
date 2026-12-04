"""Builds a bank's cipher from configuration. Configuration holds key references only, never keys."""
from __future__ import annotations

from typing import Any

from shared.crypto.envelope import EnvelopeCipher
from shared.crypto.providers import VaultTransitProvider
from shared.messages import get_message

_VAULT_PROVIDERS = ("astra_default", "bank_vault")      # bank_hsm is a later phase


async def _provider(config_service: Any, key_id: str) -> VaultTransitProvider:
    provider, _, key_name = key_id.partition("/")
    if provider not in _VAULT_PROVIDERS:
        raise ValueError(get_message("PLATFORM_KEY_PROVIDER_UNSUPPORTED", provider=provider))
    return VaultTransitProvider(
        await config_service.get_secret(f"encryption.{provider}.vault_addr"),
        await config_service.get_secret(f"encryption.{provider}.vault_token"),
        key_name,
    )


async def build_cipher(config_service: Any) -> EnvelopeCipher:
    """Writes use security.encryption.key_provider/key_ref; previous_keys stay readable until retired."""
    active = (f'{await config_service.get("security.encryption.key_provider")}/'
              f'{await config_service.get("security.encryption.key_ref")}')
    key_ids = [active, *await config_service.get("security.encryption.previous_keys")]
    return EnvelopeCipher(
        {key_id: await _provider(config_service, key_id) for key_id in key_ids},
        active,
        cache_ttl_seconds=float(await config_service.get("security.encryption.data_key_cache_seconds")),
        max_uses=int(await config_service.get("security.encryption.data_key_max_uses")),
    )


_cached: tuple[tuple, EnvelopeCipher] | None = None


async def get_cipher(config_service: Any) -> EnvelopeCipher:
    """The process's cipher, rebuilt only when the chosen keys or cache settings change (keeps its key cache)."""
    global _cached
    values = [str(await config_service.get(f"security.encryption.{name}")) for name in
              ("key_provider", "key_ref", "previous_keys", "data_key_cache_seconds", "data_key_max_uses")]
    previous = await config_service.get("security.encryption.previous_keys")
    for provider in sorted({values[0], *(key_id.partition("/")[0] for key_id in previous)}):
        if provider in _VAULT_PROVIDERS:      # an unsupported one is refused by build_cipher below
            values.append(await config_service.get_secret(f"encryption.{provider}.vault_addr"))
            values.append(await config_service.get_secret(f"encryption.{provider}.vault_token"))
    signature = tuple(values)
    if _cached is None or _cached[0] != signature:
        _cached = (signature, await build_cipher(config_service))
    return _cached[1]
