"""Report columns proved on the real database with made-up rows for a made-up bank, all rolled back."""
import datetime as dt
import socket
import uuid

import pytest
import pytest_asyncio

from modules.cts import report_service as rs
from shared.auth.rbac import BankType, Role, UserContext

BANK = "zzrpt"


def _up() -> bool:
    try:
        socket.create_connection(("localhost", 15433), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")


async def _insert(conn, table, **row):
    columns = ", ".join(row)
    marks = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", *row.values())


async def _cheque(conn, number, **extra):
    item = uuid.uuid4()
    row = dict(instrument_id=item, bank_id=BANK, presenting_bank_code="000", presenting_ifsc="ZZZZ0000000",
               drawee_ifsc="ZZZZ0000000", cheque_number=number, micr_code="000000000", account_hash="hash-" + number,
               account_last4="0000", amount_paise=100, amount_range="STANDARD", iet_deadline=0.0,
               workflow_id="w-" + number, direction="INWARD", received_at=dt.datetime.now(dt.timezone.utc))
    row.update(extra)
    await _insert(conn, "cts.cheque_instruments", **row)
    return item


async def _report(conn, name, role=Role.OPS_MANAGER):
    user = UserContext(user_id="m", role=role, bank_id=BANK, bank_type=BankType.SB)
    today = dt.date.today()
    sql, args = rs.build_query(rs.REPORTS[name], user, date_from=today - dt.timedelta(days=2),
                               date_to=today + dt.timedelta(days=1),
                               settings=rs.Settings(timezone="Asia/Kolkata", cutoffs=("00:00",), fraud_threshold=0.5))
    return [dict(r) for r in await conn.fetch(sql, *args)]


@pytest_asyncio.fixture
async def conn():
    import asyncpg

    connection = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    tx = connection.transaction()
    await tx.start()
    try:
        await _insert(connection, "platform.banks", bank_id=BANK, bank_name="Made-up test bank", bank_code="ZZR",
                      ifsc_prefix="ZZZR")
        yield connection
    finally:
        await tx.rollback()
        await connection.close()


@pytest.mark.asyncio
async def test_a_return_covered_by_a_stop_instruction_counts_as_honoured(conn):
    await _cheque(conn, "111111", final_decision="RETURN")
    await _insert(conn, "cts.stop_payment_instructions", bank_id=BANK, account_hash="hash-111111",
                  account_last4="0000", scope="SINGLE", cheque_number="111111", reason_code="LOST",
                  effective_from=dt.datetime.now(dt.timezone.utc),
                  created_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1))
    (row,) = await _report(conn, "pps-stop")
    assert (row["stop_instructions"], row["stops_honoured"]) == (1, 1)


@pytest.mark.asyncio
async def test_a_scan_after_the_cut_off_counts_and_lowers_the_score(conn):
    await _insert(conn, "cts.outward_scan_events", bank_id=BANK, scan_id="s1", outcome="ACCEPTED",
                  scanned_at=dt.datetime.now(dt.timezone.utc))
    (row,) = await _report(conn, "branch-scorecard")
    assert (row["scanned"], row["cut_off_misses"], row["score"]) == (1, 1, 0)


@pytest.mark.asyncio
async def test_overruling_the_system_and_the_outcome_of_a_flag(conn):
    now = dt.datetime.now(dt.timezone.utc)
    returned = await _cheque(conn, "222222", final_decision="RETURN")
    await _cheque_decision(conn, returned, now)
    paid = await _cheque(conn, "333333", final_decision="CONFIRM")
    await _cheque_decision(conn, paid, now)
    review = uuid.uuid4()
    await _insert(conn, "cts.human_review_items", review_id=review, instrument_id=returned, bank_id=BANK,
                  workflow_id="r1", parent_workflow_id="p", escalation_reason="x", context_bundle="{}",
                  review_deadline_at=now, status="DECIDED", reviewer_decision="RETURN",
                  reviewer_notes="ALTERATION", direction="INWARD", created_at=now)
    await _insert(conn, "cts.human_review_history", history_id=uuid.uuid4(), review_id=review, bank_id=BANK,
                  event="DECIDED", actor="rev", detail='{"decision": "RETURN"}', at=now)
    (flag,) = await _report(conn, "fraud-alteration")
    assert (flag["flagged"], flag["confirmed_concern"], flag["false_alarm"]) == (2, 1, 1)
    (person,) = await _report(conn, "review-productivity")
    assert person["overrode_system"] == 1


async def _cheque_decision(conn, item, now):
    await _insert(conn, "cts.agent_decisions", instrument_id=item, bank_id=BANK, decision="STP_CONFIRM", workflow_id=str(item),
                  processing_started_at=now, fraud_score=0.9, created_at=now)


@pytest.mark.asyncio
async def test_user_access_changes_appear_in_the_access_report(conn):
    await _insert(conn, "platform.user_access_events", bank_id=BANK, user_id="usr-1", changed_by="admin-1",
                  change="UPDATED role ops_reviewer -> ops_manager")
    (row,) = await _report(conn, "access-config", Role.COMPLIANCE_OFFICER)
    assert row["changed_by"] == "admin-1" and row["change"] == "usr-1: UPDATED role ops_reviewer -> ops_manager"
