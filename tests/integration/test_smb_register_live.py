"""Sub-member registration against the dev database; removes its own rows afterwards."""
import socket

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from shared.auth.rbac import BankType, Role, UserContext

DSN = "postgresql://yugabyte:yugabyte@localhost:15433/yugabyte"


def _up() -> bool:
    try:
        socket.create_connection(("localhost", 15433), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")


@pytest.mark.asyncio
async def test_a_registration_is_stored_once_and_listed():
    import asyncpg

    from apps.api.routers import cts_smb
    from shared.db.codecs import register_lenient_codecs

    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=register_lenient_codecs)
    app = FastAPI()
    app.state.db_pool_cts = pool
    app.include_router(cts_smb.router_v1)
    app.dependency_overrides[cts_smb.get_current_user_context] = lambda: UserContext(
        user_id="smb-register-test", role=Role.OPS_MANAGER, bank_id="kbl", bank_type=BankType.SB)
    body = {"bank_name": "Test Sub-Member (delete)", "micr_prefix": "999987", "ifsc_prefix": "ZZTS"}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post("/v1/cts/smb", json=body)
            assert first.status_code == 201, first.text
            smb_id = first.json()["sub_member_id"]
            assert (await client.post("/v1/cts/smb", json=body)).status_code == 409
            listed = (await client.get("/v1/cts/smb")).json()["sub_members"]
            assert [s["sub_member_id"] for s in listed if s["micr_prefix"] == "999987"] == [smb_id]
        assert await pool.fetchval(
            "SELECT count(*) FROM cts.micr_prefix_routing WHERE bank_id='kbl' AND micr_prefix='999987'") == 1
    finally:
        await pool.execute("DELETE FROM cts.micr_prefix_routing WHERE bank_id='kbl' AND micr_prefix='999987'")
        await pool.execute("DELETE FROM cts.sub_member_banks WHERE bank_id='kbl' AND micr_prefix='999987'")
        await pool.close()
