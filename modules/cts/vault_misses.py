"""Cheques that missed the signature or positive pay vault, for the vault screen. Only the last four digits are kept."""
from __future__ import annotations

from typing import Any, Optional

import structlog

log = structlog.get_logger()

_MISSES = {"VAULT_MISS", "NO_SIGNATURE_IN_VAULT", "VAULT_ERROR", "SMB_PROXY_UNAVAILABLE", "PPS_MISS"}


def is_miss(reason: Optional[str], outcome: str) -> bool:
    """A model outage is not a vault miss, and a positive pay miss that did not affect the cheque is not listed."""
    return reason in _MISSES and outcome != "PROCEED"


class Watched:
    """A vault that remembers why its last lookup missed (the activity result does not carry it). One per call."""

    def __init__(self, vault: Any) -> None:
        self._vault = vault
        self.miss_reason: Optional[str] = None

    async def lookup(self, *args, **kwargs):
        result = await self._vault.lookup(*args, **kwargs)
        self.miss_reason = result.miss_reason
        return result

    def __getattr__(self, name: str):
        return getattr(self._vault, name)


async def record(pool: Any, *, bank_id: str, instrument_id: str, account_number: str, vault_type: str, reason: str,
                 routed_to: str) -> None:
    """Best effort: failing to list a miss must never change or delay the cheque's decision."""
    if pool is None:
        return
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO cts.vault_miss_events (bank_id, instrument_id, account_last4, vault_type, miss_reason, routed_to) "
                "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (bank_id, instrument_id, vault_type) DO NOTHING",
                bank_id, instrument_id, (account_number or "")[-4:], vault_type, reason, routed_to)
    except Exception as exc:  # noqa: BLE001
        log.warning("cts.vault_miss_not_recorded", bank_id=bank_id, instrument_id=instrument_id, error=type(exc).__name__)
