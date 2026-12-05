"""Sign-in records on the real database (rolled back). Every insert used to fail: the tables wanted UUIDs that real
user and session ids never are, and the failure was only a warning."""
import socket
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import pytest_asyncio

from shared.audit import request_origin
from shared.auth.auth_service import AuthService


def _up() -> bool:
    try:
        socket.create_connection(("localhost", 15433), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn

    async def execute(self, *args):
        return await self.conn.execute(*args)


@pytest_asyncio.fixture
async def conn():
    import asyncpg

    connection = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    tx = connection.transaction()
    await tx.start()
    try:
        yield connection
    finally:
        await tx.rollback()
        await connection.close()


def _service(conn):
    return AuthService(mfa=None, session_service=None, account_store=None, connector=object(), db_pool=_Pool(conn))


@pytest.mark.asyncio
async def test_a_sign_in_is_saved_with_the_full_address_and_browser(conn):
    request_origin.set_origin("203.0.113.7", "Made-up Browser/1.0")
    service = _service(conn)
    await service._log_event(bank_id="zzlog", bank_type="SB", user_id="zz-someone", username="zz-someone",
                             role="ops_manager", event_type="LOGIN_SUCCESS", session_id="Abc_def-123", mfa_used=True)
    row = await conn.fetchrow("SELECT * FROM platform.login_events WHERE bank_id = 'zzlog'")
    assert (row["user_id"], row["ip_address"], row["user_agent"], row["mfa_used"]) == (
        "zz-someone", "203.0.113.7", "Made-up Browser/1.0", True)


@pytest.mark.asyncio
async def test_a_session_is_saved_and_signing_out_is_recorded(conn):
    request_origin.set_origin("203.0.113.8", "B")
    service = _service(conn)
    claims = SimpleNamespace(bank_id="zzlog", user_id="zz-someone", username="zz-someone", role="ops_manager",
                             bank_type="SB", session_id="sess-1", expires_at=4_000_000_000)
    await service._persist_session(SimpleNamespace(session_id="sess-1", expires_at=4_000_000_000, claims=claims))
    await service.record_logout(claims)
    session = await conn.fetchrow("SELECT * FROM platform.user_sessions WHERE session_id = 'sess-1'")
    assert (session["ip_address"], session["revoke_reason"]) == ("203.0.113.8", "LOGOUT")
    assert await conn.fetchval("SELECT event_type FROM platform.login_events WHERE bank_id = 'zzlog'") == "LOGOUT"


@pytest.mark.asyncio
async def test_records_younger_than_seven_years_cannot_be_deleted_or_rewritten(conn):
    import asyncpg

    for sql in ("INSERT INTO platform.login_events (bank_id,bank_type,user_id,event_type) VALUES ('zzlog','SB','u','LOGOUT')",
                "INSERT INTO platform.user_activity (bank_id,user_id,kind,page) VALUES ('zzlog','u','PAGE_ENTER','/cts')"):
        await conn.execute(sql)
    for sql in ("DELETE FROM platform.login_events WHERE bank_id='zzlog'",
                "DELETE FROM platform.user_activity WHERE bank_id='zzlog'",
                "UPDATE platform.user_activity SET page='/x' WHERE bank_id='zzlog'"):
        with pytest.raises(asyncpg.exceptions.RaiseError):
            async with conn.transaction():
                await conn.execute(sql)


@pytest.mark.asyncio
async def test_forcing_a_user_out_ends_the_session_the_sign_in_check_reads(conn):
    from apps.api.routers import users

    await conn.execute("INSERT INTO platform.user_sessions (session_id,user_id,bank_id,expires_at) "
                       "VALUES ('zz-sess','zz-someone','zzlog', now() + interval '1 hour')")
    assert await users.end_all_sessions(_Pool(conn), None, bank_id="zzlog", user_id="zz-someone",
                                        username="zz-someone", bank_type="SB") == 1
    assert await conn.fetchval("SELECT 1 FROM cts.revoked_sessions WHERE session_id = 'zz-sess'") == 1
    assert await conn.fetchval("SELECT event_type FROM platform.login_events WHERE bank_id='zzlog'") == "FORCE_LOGOUT"


@pytest.mark.asyncio
async def test_a_renewed_session_is_recorded_and_the_old_one_marked(conn):
    claims = SimpleNamespace(bank_id="zzlog", user_id="zz-someone", role="ops_manager", mfa_authenticated=True)
    await conn.execute("INSERT INTO platform.user_sessions (session_id,user_id,bank_id,expires_at) "
                       "VALUES ('old','zz-someone','zzlog', now() + interval '1 hour')")
    claims.session_id = "old"
    service = _service(conn)
    service._issue_from_claims = lambda c, mfa_authenticated: SimpleNamespace(
        session_id="new", expires_at=4_000_000_000, claims=claims)
    await service.refresh(claims)
    rows = {r["session_id"]: r["revoke_reason"] for r in await conn.fetch(
        "SELECT session_id, revoke_reason FROM platform.user_sessions WHERE bank_id='zzlog'")}
    assert rows == {"old": "RENEWED", "new": None}
