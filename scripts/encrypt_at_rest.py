"""Encrypt data that was stored before encryption at rest was switched on. Safe to run again.

    python scripts/encrypt_at_rest.py --bank-id kbl

Reads ASTRA_SECRET_* variables (dev). Names: encrypts and clears the plain column. Images: rewrites
each unencrypted object so the bucket's default encryption applies, then checks it did.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_NAME_COLUMNS = (("inward_drawee_name", "drawee_name"), ("outward_payee_name", "payee_name"))
_SSE_HEADER = "x-amz-server-side-encryption"


async def encrypt_names(conn: Any, bank_id: str, key: str) -> int:
    if not key:
        raise ValueError("pii_enc_key is empty")
    total = 0
    for table, column in _NAME_COLUMNS:
        status = await conn.execute(
            f"UPDATE cts.{table} SET {column}_enc = pgp_sym_encrypt({column}, $2), {column} = NULL "
            f"WHERE bank_id = $1 AND {column} IS NOT NULL",
            bank_id, key,
        )
        total += int(status.split()[-1])
    return total


def _encrypted(client: Any, bucket: str, name: str) -> bool:
    meta = client.stat_object(bucket, name).metadata or {}
    return any(k.lower().startswith(_SSE_HEADER) for k in meta)


def encrypt_objects(client: Any, buckets: list[str]) -> tuple[int, int]:
    """Returns (rewritten and verified, failed)."""
    done = failed = 0
    for bucket in buckets:
        for obj in client.list_objects(bucket, recursive=True):
            if obj.is_dir or _encrypted(client, bucket, obj.object_name):
                continue
            response = client.get_object(bucket, obj.object_name)
            try:
                data = response.read()
                content_type = (response.headers or {}).get("content-type") or "application/octet-stream"
            finally:
                response.close()
                response.release_conn()
            client.put_object(bucket, obj.object_name, io.BytesIO(data), len(data), content_type=str(content_type))
            if _encrypted(client, bucket, obj.object_name):
                done += 1
            else:
                failed += 1
    return done, failed


async def _main(bank_id: str) -> int:
    import asyncpg
    from minio import Minio
    from shared.storage.buckets import REQUIRED_BUCKETS
    from shared.storage.minio_client import MinioObjectStore

    env = os.environ   # operator script, run outside the application
    endpoint = env.get("MINIO_ENDPOINT", "localhost:19000")
    secure = env.get("MINIO_SECURE", "false").lower() == "true"
    access, secret = env["ASTRA_SECRET_MINIO_ACCESS_KEY"], env["ASTRA_SECRET_MINIO_SECRET_KEY"]
    store = MinioObjectStore(endpoint, access, secret, secure=secure)
    client = Minio(endpoint, access_key=access, secret_key=secret, secure=secure)
    buckets = sorted({b.name for b in client.list_buckets()} | {b for b in REQUIRED_BUCKETS if client.bucket_exists(b)})   # test buckets too
    for bucket in buckets:
        await store.ensure_bucket(bucket)
    done, failed = encrypt_objects(client, buckets)
    print(f"objects encrypted: {done}, failed: {failed}")

    conn = await asyncpg.connect(env["ASTRA_SECRET_DB_CTS_DSN"])
    try:
        key = env[f"ASTRA_SECRET_BANKS_{bank_id.upper()}_PII_ENC_KEY"]
        print(f"names encrypted: {await encrypt_names(conn, bank_id, key)}")
    finally:
        await conn.close()
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bank-id", required=True)
    sys.exit(asyncio.run(_main(parser.parse_args().bank_id)))
