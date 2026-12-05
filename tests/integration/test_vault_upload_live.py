"""Vault Upload through the API against the dev database and Redis: every template must really be stored.

Uses a made-up account and removes its own rows afterwards.
"""
import socket
import uuid
from types import SimpleNamespace

import pytest

from shared.auth.rbac import BankType, Role, UserContext

DSN = "postgresql://yugabyte:yugabyte@localhost:15433/yugabyte"
REDIS = "redis://localhost:16379/0"
PEPPER = "test-only-pepper"
BANK = "kbl"


def _up(port: int) -> bool:
    try:
        socket.create_connection(("localhost", port), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not (_up(15433) and _up(16379)), reason="dev YugabyteDB / Redis not reachable")


@pytest.mark.asyncio
async def test_every_template_type_is_stored_and_shows_in_the_history(monkeypatch):
    import asyncpg
    import redis.asyncio as aioredis
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from apps.api.routers import cts_outward_core, vault_upload
    from apps.api.vault_wiring import wire_vault_upload
    from modules.cts.vaults.canceled_leaf_bloom import CanceledLeafBloom, leaf_item
    from shared.config.config_service import config_service
    from shared.db.codecs import register_lenient_codecs
    from shared.utils.pii_crypto import hash_account_number

    async def secret(key):
        return PEPPER if key == "pii_hash_pepper" else "test-only-encryption-key"

    monkeypatch.setattr(config_service, "get_secret", secret)

    account = "9999" + str(uuid.uuid4().int)[:10]
    h = hash_account_number(account, BANK, PEPPER)
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=register_lenient_codecs)
    redis = aioredis.from_url(REDIS, decode_responses=True)
    app = FastAPI()
    app.state.db_pool_cts, app.state.redis_cts = pool, redis
    app.include_router(vault_upload.router_v1)
    app.include_router(cts_outward_core.router_v1)
    admin = UserContext(user_id="vault-upload-test", role=Role.BANK_IT_ADMIN, bank_id=BANK, bank_type=BankType.SB)
    app.dependency_overrides[vault_upload.get_current_user_context] = lambda: admin
    app.dependency_overrides[cts_outward_core.get_current_user_context] = lambda: admin
    batches: list[str] = []
    # The quick filter cannot forget one entry, so the bank's filter is put back as it was found.
    raw = aioredis.from_url(REDIS)
    filter_keys = (f"bloom:canceled:{BANK}", f"bloom:canceled:{BANK}:bits", f"bloom:canceled:{BANK}:bits:params")
    found = {k: await raw.dump(k) for k in filter_keys}
    try:
        await wire_vault_upload(app, SimpleNamespace(get_secret=secret))
        files = {
            "CHEQUE_BOOK": f"action,account_number,series_start,series_end,issued_date\nUPSERT,{account},000001,000003,2026-08-01\n",
            "LEAF_STATUS": f"action,account_number,cheque_number,new_status\nUPSERT,{account},000002,STOPPED\n",
            "ACCOUNT_DETAIL": f"action,account_number,holder_seq,holder_name,role\nUPSERT,{account},1,Test Holder,PRIMARY\n",
            "SIGNATURE": f"action,account_number,signatory_id,mandate_rule,quorum_n\nUPSERT,{account},SIG001,ANY_ONE,\n",
            "PPS": f"action,account_number,cheque_number,cheque_date,amount,payee_name\nUPSERT,{account},000003,2026-12-01,0.29,Test Payee\n",
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for vault_type, content in files.items():
                r = await client.post(f"/v1/cts/vault/upload/{vault_type}",
                                      files={"file": (f"{vault_type}.csv", content, "text/csv")})
                body = r.json()
                batches.append(body.get("batch_id"))
                assert (r.status_code, body["rows_processed"], body["errors"]) == (200, 1, []), vault_type

            history = (await client.get("/v1/cts/vault/upload/batches?limit=100")).json()
            assert set(batches) <= {i["batch_id"] for i in history["items"]}

            unknown = (await client.post("/v1/cts/vault/upload/LEAF_STATUS", files={"file": (
                "unknown.csv", f"action,account_number,cheque_number,new_status\nUPSERT,{account},999999,STOPPED\n",
                "text/csv")})).json()
            batches.append(unknown["batch_id"])
            assert (unknown["status"], unknown["rows_processed"], unknown["rows_failed"]) == ("FAILED", 0, 1)

            bad = (await client.post("/v1/cts/vault/upload/PPS", files={"file": (
                "bad.csv", f"action,account_number,cheque_number,cheque_date,amount,payee_name\nUPSERT,{account},1,not-a-date,1,X\n",
                "text/csv")})).json()
            batches.append(bad["batch_id"])
            errors = await client.get(f"/v1/cts/vault/batches/{bad['batch_id']}/errors.csv")
            assert errors.status_code == 200 and "not-a-date" in errors.text

        async with pool.acquire() as conn:
            async def one(sql):
                return await conn.fetchval(sql, BANK, h)

            where = " WHERE bank_id=$1 AND account_hash=$2"
            assert await one("SELECT count(*) FROM cts.cheque_books" + where) == 1
            assert await one("SELECT count(*) FROM cts.cheque_leaves" + where) == 3
            assert await one("SELECT status FROM cts.cheque_leaves" + where + " AND cheque_number='000002'") == "STOPPED"
            assert await one("SELECT holder_name_display FROM cts.account_vault_detail" + where) == "T***"
            assert await one("SELECT quorum_n FROM cts.account_signatories" + where) == 1
            assert await one("SELECT amount_paise FROM cts.pps_vault_entries" + where) == 29
        assert await redis.hget(f"chq:{BANK}:{h}:000002", "status") == "STOPPED"
        assert await redis.keys(f"pps:{BANK}:{h}*")
        assert await CanceledLeafBloom(redis_client=redis, bank_id=BANK).check_serial(leaf_item(account, "000002"))
        assert not await CanceledLeafBloom(redis_client=redis, bank_id=BANK).check_serial(leaf_item("1" + account, "000002"))
    finally:
        async with pool.acquire() as conn:
            for table in ("cheque_books", "cheque_books_history", "cheque_leaves", "cheque_leaves_history",
                          "account_vault_detail", "account_vault_detail_history", "account_signatories",
                          "pps_vault_entries", "pps_vault_entries_history"):
                if await conn.fetchval("SELECT to_regclass($1)::text", f"cts.{table}"):
                    await conn.execute(f"DELETE FROM cts.{table} WHERE bank_id=$1 AND account_hash=$2", BANK, h)
            for batch in batches:
                if batch:
                    await conn.execute("DELETE FROM cts.vault_upload_batches WHERE id::text=$1", batch)
        for key in await redis.keys(f"*{h}*"):
            await redis.delete(key)
        for key, dumped in found.items():
            await raw.delete(key)
            if dumped is not None:
                await raw.restore(key, 0, dumped)
        await raw.aclose()
        await redis.aclose()
        await pool.close()


@pytest.mark.asyncio
async def test_without_the_hashing_secret_nothing_claims_to_be_stored():
    from fastapi import FastAPI

    from apps.api.vault_wiring import wire_vault_upload

    async def missing(key):
        raise KeyError(key)

    app = FastAPI()
    app.state.db_pool_cts, app.state.redis_cts = object(), object()
    await wire_vault_upload(app, SimpleNamespace(get_secret=missing))
    assert app.state.cheque_leaf_vault_factory is None
    assert app.state.pps_vault_factory is None


@pytest.mark.asyncio
async def test_an_uploaded_stop_is_given_to_the_quick_filter():
    from unittest.mock import AsyncMock, MagicMock

    from fastapi import FastAPI

    from apps.api.vault_wiring import wire_vault_upload

    async def secret(key):
        return PEPPER

    redis = MagicMock(execute_command=AsyncMock(), hset=AsyncMock())
    conn = MagicMock(fetchrow=AsyncMock(return_value={"id": 1, "status": "ACTIVE"}), execute=AsyncMock())
    conn.transaction.return_value = MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False))
    pool = MagicMock()
    pool.acquire.return_value = MagicMock(__aenter__=AsyncMock(return_value=conn),
                                          __aexit__=AsyncMock(return_value=False))
    app = FastAPI()
    app.state.db_pool_cts, app.state.redis_cts = pool, redis
    await wire_vault_upload(app, SimpleNamespace(get_secret=secret))
    vault = app.state.cheque_leaf_vault_factory(BANK)
    assert await vault.set_leaf_status("12345678", "000007", "STOPPED", "UPSERT", "tester")
    from modules.cts.vaults.canceled_leaf_bloom import leaf_item
    redis.execute_command.assert_any_await("BF.ADD", f"bloom:canceled:{BANK}", leaf_item("12345678", "000007"))


def test_the_api_connects_vault_upload_at_startup():
    from pathlib import Path

    source = Path("apps/api/main.py").read_text(encoding="utf-8")
    assert "await wire_vault_upload(app, config_service)" in source
