"""Move stored names from the old column encryption to the envelope format. Safe to run again.

    python scripts/move_names_to_envelope.py --bank-id kbl

Copies each table to <table>_pre_envelope first (old ciphertext only). A row is replaced only after the new
value has been decrypted and compared. Drop the copies once the names have been checked on screen.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.crypto.envelope import EnvelopeCipher, FieldContext   # noqa: E402

_TABLES = (("inward_drawee_name", "drawee_name"), ("outward_payee_name", "payee_name"))


async def move_names(conn: Any, bank_id: str, old_key: str, cipher: EnvelopeCipher) -> tuple[int, int]:
    """Returns (moved, failed verification)."""
    moved = failed = 0
    for table, column in _TABLES:
        await conn.execute(f"CREATE TABLE IF NOT EXISTS cts.{table}_pre_envelope AS SELECT * FROM cts.{table}")
        rows = await conn.fetch(
            f"SELECT instrument_id, {column}_enc AS stored, "
            f"CASE WHEN substring({column}_enc from 1 for 2) = '\\x4145'::bytea THEN NULL "
            f"ELSE pgp_sym_decrypt({column}_enc, $2) END AS name "
            f"FROM cts.{table} WHERE bank_id = $1 AND {column}_enc IS NOT NULL",
            bank_id, old_key,
        )
        for row in rows:
            if row["stored"][:2] == b"AE":
                continue
            context = FieldContext(bank_id=bank_id, table=f"cts.{table}", column=column,
                                   record_id=str(row["instrument_id"]))
            blob = await cipher.encrypt(row["name"].encode(), context)
            if (await cipher.decrypt(blob, context)).decode() != row["name"]:
                failed += 1
                continue
            await conn.execute(
                f"UPDATE cts.{table} SET {column}_enc = $3 WHERE bank_id = $1 AND instrument_id = $2",
                bank_id, row["instrument_id"], blob,
            )
            moved += 1
    return moved, failed


async def _main(bank_id: str) -> int:
    import os
    import asyncpg
    from shared.config.config_service import _LAYER3_DEFAULTS
    from shared.crypto.providers import VaultTransitProvider

    env = os.environ    # operator script, run outside the application
    key_id = f'{_LAYER3_DEFAULTS["security.encryption.key_provider"]}/{_LAYER3_DEFAULTS["security.encryption.key_ref"]}'
    provider = VaultTransitProvider(env["ASTRA_SECRET_ENCRYPTION_ASTRA_DEFAULT_VAULT_ADDR"],
                                    env["ASTRA_SECRET_ENCRYPTION_ASTRA_DEFAULT_VAULT_TOKEN"], key_id.split("/")[1])
    cipher = EnvelopeCipher({key_id: provider}, key_id)
    await cipher.check_key(key_id)
    conn = await asyncpg.connect(env["ASTRA_SECRET_DB_CTS_DSN"])
    try:
        moved, failed = await move_names(conn, bank_id, env[f"ASTRA_SECRET_BANKS_{bank_id.upper()}_PII_ENC_KEY"], cipher)
    finally:
        await conn.close()
    print(f"names moved: {moved}, failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bank-id", required=True)
    sys.exit(asyncio.run(_main(parser.parse_args().bank_id)))
