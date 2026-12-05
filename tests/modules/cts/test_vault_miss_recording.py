"""The worker records the vault misses that sent a cheque away from the automatic path."""
from types import SimpleNamespace

import pytest

from modules.cts import vault_misses


@pytest.mark.parametrize("reason,outcome,recorded", [
    ("NO_SIGNATURE_IN_VAULT", "HUMAN_REVIEW", True),
    ("VAULT_ERROR", "HUMAN_REVIEW", True),
    ("PPS_MISS", "HUMAN_REVIEW", True),
    ("PPS_MISS", "PROCEED", False),          # below the positive pay amount: nothing was missing that mattered
    ("MODEL_UNAVAILABLE", "HUMAN_REVIEW", False),
    (None, "PROCEED", False),
])
def test_what_counts_as_a_miss(reason, outcome, recorded):
    assert vault_misses.is_miss(reason, outcome) is recorded


@pytest.mark.asyncio
async def test_the_watched_vault_remembers_why_the_lookup_missed():
    class Vault:
        async def lookup(self, account, cheque):
            return SimpleNamespace(miss_reason="PPS_MISS")

    watched = vault_misses.Watched(Vault())
    await watched.lookup("1", "2")
    assert watched.miss_reason == "PPS_MISS"
