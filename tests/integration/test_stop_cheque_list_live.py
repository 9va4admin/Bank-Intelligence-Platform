"""The stop-cheque list and the sync counts read the real tables (rolled back). A wrong column or table name used to
be swallowed and shown as an empty list."""
import datetime as dt
import socket
from types import SimpleNamespace

import pytest

from apps.api.routers import cts_vault_ops as ops
from shared.auth.rbac import BankType, Role, UserContext


def _up() -> bool:
    try:
        socket.create_connection(("localhost", 15433), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")


@pytest.mark.asyncio
async def test_a_saved_stop_instruction_is_listed_and_counted():
    import asyncpg

    conn = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute("INSERT INTO platform.banks (bank_id, bank_name, bank_code, ifsc_prefix) "
                           "VALUES ('zzstp', 'Made-up test bank', 'ZZS', 'ZZZS')")
        await conn.execute(
            "INSERT INTO cts.stop_payment_instructions (bank_id, account_hash, account_last4, scope, cheque_number, "
            "reason_code, effective_from) VALUES ('zzstp', 'h', '0000', 'SINGLE_CHEQUE', '111111', 'LOST', $1)",
            dt.datetime.now(dt.timezone.utc))
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool_cts=conn)))
        user = UserContext(user_id="m", role=Role.OPS_MANAGER, bank_id="zzstp", bank_type=BankType.SB)

        listed = await ops.list_vault_stop_cheques(request, ctx=user, include_revoked=False, limit=10)
        assert [(i.cheque_number, i.reason) for i in listed.instructions] == [("111111", "LOST")]
        everything = await ops.list_vault_stop_cheques(request, ctx=user, include_revoked=True, limit=10)
        assert everything.total_count == 1

        sync = await ops.get_vault_sync_status_v2(request, ctx=user)
        assert sync.status.stop_cheque_records_loaded == 1
    finally:
        await tx.rollback()
        await conn.close()


@pytest.mark.asyncio
async def test_an_uploaded_stopped_leaf_is_listed_and_counted():
    """Vault Upload writes cheque_leaves; those stops must not be missing from the screen."""
    import asyncpg

    conn = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    tx = conn.transaction()
    await tx.start()
    try:
        for number, state in (("000002", "STOPPED"), ("000003", "ACTIVE"), ("000004", "LOST")):
            await conn.execute(
                "INSERT INTO cts.cheque_leaves (bank_id, account_hash, account_number_last4, cheque_number, status) "
                "VALUES ('zzstp', 'h', '4321', $1, $2)", number, state)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool_cts=conn)))
        user = UserContext(user_id="m", role=Role.OPS_MANAGER, bank_id="zzstp", bank_type=BankType.SB)

        listed = await ops.list_vault_stop_cheques(request, ctx=user, include_revoked=False, limit=10)
        assert sorted((i.cheque_number, i.account_display, i.reason, i.status) for i in listed.instructions) == [
            ("000002", "****4321", "STOPPED", "ACTIVE"), ("000004", "****4321", "LOST", "ACTIVE")]
        sync = await ops.get_vault_sync_status_v2(request, ctx=user)
        assert sync.status.stop_cheque_records_loaded == 2
    finally:
        await tx.rollback()
        await conn.close()


@pytest.mark.asyncio
async def test_vault_health_reads_the_real_columns():
    import asyncpg

    conn = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    try:
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool_cts=conn)))
        user = UserContext(user_id="m", role=Role.OPS_MANAGER, bank_id="zzstp", bank_type=BankType.SB)
        health = await ops.get_vault_health(request, ctx=user)
        assert (health.sig_status, health.pps_status) == ("EMPTY", "EMPTY")   # UNKNOWN meant the query failed
    finally:
        await conn.close()
