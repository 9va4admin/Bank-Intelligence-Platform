"""Connects the Vault Upload routes to the real vaults.

Without this the routes had no database and no vault, so nothing uploaded was ever stored. A vault is offered only when
the database, Redis and the account hashing secret are all there; otherwise every row is reported as not stored.
"""
from typing import Any

import structlog

from modules.cts.vaults.account_vault import AccountVault
from modules.cts.vaults.canceled_leaf_bloom import CanceledLeafBloom
from modules.cts.vaults.cheque_leaf_vault import ChequeLeafVault
from modules.cts.vaults.pps_vault import PPSVault
from modules.cts.vaults.signature_vault import SignatureVault

log = structlog.get_logger()

_VAULTS = {
    "cheque_leaf_vault_factory": ChequeLeafVault,
    "account_vault_factory": AccountVault,
    "signature_vault_factory": SignatureVault,
    "pps_vault_factory": PPSVault,
}


async def wire_vault_upload(app: Any, config_service: Any) -> None:
    db_pool = getattr(app.state, "db_pool_cts", None)
    redis = getattr(app.state, "redis_cts", None)
    app.state.db_pool = db_pool   # batch history and error files read this name
    try:
        pepper = await config_service.get_secret("pii_hash_pepper")   # same secret the worker hashes lookups with
    except Exception as exc:  # noqa: BLE001
        log.error("vault_upload.pepper_unavailable", error=str(exc))
        pepper = ""

    def factory(vault_class):
        def build(bank_id: str):
            extra = {}
            if vault_class is ChequeLeafVault:   # an uploaded stop also goes to the quick filter the cheque check reads
                extra["bloom_filter"] = CanceledLeafBloom(redis_client=redis, bank_id=bank_id)
            vault = vault_class(bank_id=bank_id, pepper=pepper, db_pool=db_pool, **extra)
            vault.connect(redis_client=redis)
            return vault
        return build

    ready = bool(db_pool and redis and pepper)
    for name, vault_class in _VAULTS.items():
        setattr(app.state, name, factory(vault_class) if ready else None)
    if not ready:
        log.error("vault_upload.not_connected", database=bool(db_pool), redis=bool(redis), pepper=bool(pepper))
