"""Outward review decision against the dev database: it is remembered and says when no instrument record exists.

Uses a made-up instrument id and removes its own row afterwards.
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


@pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")
@pytest.mark.asyncio
async def test_a_held_cheque_approval_is_recorded_once_and_reports_no_release():
    import asyncpg
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from apps.api.routers import cts_outward_data
    from shared.auth.rbac import BankType, Role, UserContext
    from shared.db.codecs import register_lenient_codecs

    instrument = f"zz-test-{uuid.uuid4().hex[:10]}"
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=register_lenient_codecs)
    app = FastAPI()
    app.state.db_pool_cts = pool

    async def config(bank_id):
        return {"maker_checker_enabled": False}

    app.state.config_service = SimpleNamespace(get_cts_config=config)
    app.include_router(cts_outward_data.router_v1)
    user = UserContext(user_id="outward-decision-test", role=Role.OPS_MANAGER, bank_id="kbl", bank_type=BankType.SB)
    app.dependency_overrides[cts_outward_data.get_current_user_context] = lambda: user
    body = {"action": "CONFIRMED", "reason": "test", "reason_category": "confirm"}
    url = f"/v1/cts/outward/review/{instrument}/decide"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post(url, json=body)
            second = await client.post(url, json=body)
        assert (first.status_code, first.json()["released_to_lot"]) == (200, False)
        assert second.status_code == 409
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT status FROM cts.outward_review_stage WHERE instrument_id=$1", instrument) == "FINAL"
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM cts.outward_review_stage WHERE bank_id='kbl' AND instrument_id=$1", instrument)
        await pool.close()
