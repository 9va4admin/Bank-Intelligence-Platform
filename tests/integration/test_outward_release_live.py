"""A held outward cheque approved in Human Review lands in a lot, against the dev database.

Uses made-up ids and removes its own rows afterwards.
"""
import socket
import uuid
from types import SimpleNamespace

import pytest

DSN = "postgresql://yugabyte:yugabyte@localhost:15433/yugabyte"


def _up() -> bool:
    try:
        socket.create_connection(("localhost", 15433), timeout=1).close()
        return True
    except OSError:
        return False


class Cipher:
    async def encrypt(self, data, ctx):
        return b"enc:" + data[::-1]

    async def decrypt(self, blob, ctx):
        return blob[4:][::-1]


@pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")
@pytest.mark.asyncio
async def test_approval_with_a_correction_puts_the_cheque_in_a_lot_and_tells_ops(monkeypatch):
    import asyncpg
    from datetime import date, timedelta
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from apps.api.routers import cts_outward_data
    from modules.cts import outward_release as rel
    from modules.cts.report_service import REPORTS, Settings, build_query
    from modules.cts.workflows.activities.persist_outward_instrument import PersistOutwardInstrumentInput
    from shared.auth.rbac import BankType, Role, UserContext
    from shared.db.codecs import register_lenient_codecs
    from shared.utils.instrument_uuid import to_instrument_uuid

    tag = uuid.uuid4().hex[:10]
    instrument, branch, cheque = f"zz-test-{tag}", f"ZZ{tag[:6]}", str(uuid.uuid4().int)[:6]
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=register_lenient_codecs)

    async def keys():
        return Cipher(), "test-only-pepper"

    monkeypatch.setattr(cts_outward_data, "_release_keys", keys)
    app = FastAPI()
    app.state.db_pool_cts = pool

    async def config(bank_id):
        # a cut-off at midnight: an item held "yesterday" has missed its session
        return {"maker_checker_enabled": False, "outward_session_cutoffs": ["00:00"]}

    app.state.config_service = SimpleNamespace(get_cts_config=config)
    app.include_router(cts_outward_data.router_v1)
    user = UserContext(user_id="outward-release-test", role=Role.OPS_MANAGER, bank_id="kbl", bank_type=BankType.SB)
    app.dependency_overrides[cts_outward_data.get_current_user_context] = lambda: user
    url = f"/v1/cts/outward/review/{instrument}/decide"
    held = PersistOutwardInstrumentInput(
        bank_id="kbl", instrument_id=instrument, scan_id=f"S-{tag}", bank_ifsc="KARB0000001", session_id=f"SES-{tag}",
        branch_id=branch, micr_line=f"{cheque} 575052001", cheque_number=cheque, amount_str=None,
        cheque_date=(date.today() - timedelta(days=3)).isoformat(), image_front_url="s3://b/f", image_rear_url="s3://b/r",
        payee_account_number="1234567890")
    try:
        async with pool.acquire() as conn:
            await rel.store_held(conn, held, "INSTRUMENT_DATA_MISSING", Cipher())
            await conn.execute("UPDATE cts.outward_held SET created_at = now() - interval '2 days' WHERE instrument_id=$1", instrument)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            body = {"action": "CONFIRMED", "reason": "checked", "reason_category": "confirm"}
            refused = await client.post(url, json=body)
            ok = await client.post(url, json={**body, "corrections": {"amount": "750.50"}})
        assert refused.status_code == 422, refused.text           # amount missing: nothing recorded, so it can be retried
        assert ok.status_code == 200, ok.text
        reply = ok.json()
        assert (reply["released_to_lot"], reply["carried_forward"]) == (True, True)
        assert reply["lot_id"] and reply["lot_id"] in reply["message"]
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT lot_id, amount_paise, status FROM cts.cheque_instruments WHERE instrument_id=$1",
                                      to_instrument_uuid("kbl", instrument))
            assert (row["lot_id"], row["amount_paise"]) == (reply["lot_id"], 75050)
            assert await conn.fetchval("SELECT status FROM cts.outward_held WHERE instrument_id=$1", instrument) == "RELEASED"
            assert await conn.fetchval("SELECT count(*) FROM platform.user_notifications WHERE body LIKE $1", f"%{instrument}%") >= 1
            sql, args = build_query(REPORTS["outward-carried-forward"], user, date_from=date.today() - timedelta(days=1),
                                    date_to=date.today() + timedelta(days=1), settings=Settings())
            rows = await conn.fetch(sql, *args)
            assert any(r["instrument_id"] == instrument for r in rows)
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM cts.outward_held WHERE instrument_id=$1", instrument)
            await conn.execute("DELETE FROM cts.outward_review_stage WHERE instrument_id=$1", instrument)
            await conn.execute("DELETE FROM cts.cheque_instruments WHERE instrument_id=$1", to_instrument_uuid("kbl", instrument))
            await conn.execute("DELETE FROM cts.lots WHERE branch_id=$1", branch)
            await conn.execute("DELETE FROM platform.user_notifications WHERE body LIKE $1", f"%{instrument}%")
        await pool.close()
