"""The review record SQL against the real database (rolled back): stand-in tests cannot see column type errors."""
import datetime as dt
import socket
import uuid

import pytest

from modules.cts import report_service as rs, review_queue
from shared.auth.rbac import BankType, Role, UserContext


def _up() -> bool:
    try:
        socket.create_connection(("localhost", 15433), timeout=1).close()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")
@pytest.mark.asyncio
async def test_a_maker_checker_review_is_recorded_and_reported():
    import asyncpg

    bank, item = "kbl", str(uuid.uuid4())
    workflow = f"cts-humanreview-{bank}-{item}"
    common = dict(bank_id=bank, direction="INWARD", instrument_ref=item)
    conn = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    tx = conn.transaction()
    await tx.start()
    try:
        for _ in range(2):   # the workflow and the queue listener both open the item
            review_id = await review_queue.open_item(
                conn, bank_id=bank, direction="INWARD", instrument_id=item, workflow_id=workflow,
                parent_workflow_id="p", escalation_reason="r", context_bundle={},
                review_deadline_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))
        assert await review_queue.assign_by_instrument(conn, reviewer_id="maker", **common)
        assert await review_queue.record_maker_decision(conn, decision="RETURN", reviewer_id="maker",
                                                        notes="STOP_PAYMENT", **common)
        assert await review_queue.escalate(conn, bank_id=bank, workflow_id=workflow, actor="maker", reason="MAKER") == 2
        assert await review_queue.assign_by_instrument(conn, reviewer_id="checker", **common)
        assert await review_queue.decide_by_instrument(conn, decision="CONFIRM", reviewer_id="checker", notes="ok", **common)

        events = await conn.fetch("SELECT event, actor FROM cts.human_review_history WHERE review_id = $1", review_id)
        assert sorted(e["event"] for e in events) == ["ASSIGNED", "ASSIGNED", "CREATED", "DECIDED", "ESCALATED",
                                                      "MAKER_DECIDED"]

        user = UserContext(user_id="m", role=Role.OPS_MANAGER, bank_id=bank, bank_type=BankType.SB)
        today = dt.date.today()
        found = {}
        for report in ("maker-checker", "review-productivity", "return-reasons"):
            sql, args = rs.build_query(rs.REPORTS[report], user, date_from=today - dt.timedelta(days=1),
                                       date_to=today + dt.timedelta(days=1), settings=rs.Settings())
            found[report] = await conn.fetch(sql, *args)
        (row,) = [r for r in found["maker-checker"] if r["instrument"] == item]
        assert (row["maker"], row["maker_decision"], row["checker"], row["checker_decision"]) == (
            "maker", "RETURN", "checker", "CONFIRM")
        mine = [r for r in found["review-productivity"] if r["reviewer"] in ("maker", "checker")]
        assert sorted(r["reviewer"] for r in mine) == ["checker", "maker"]
        assert all(r["average_handling_s"] is not None for r in mine)
    finally:
        await tx.rollback()
        await conn.close()


@pytest.mark.skipif(not _up(), reason="dev YugabyteDB not reachable")
@pytest.mark.asyncio
@pytest.mark.parametrize("outcome,status,decision", [("TIMEOUT_AUTO_RETURNED", "TIMED_OUT", None),
                                                     ("MAKER_AUTO_FILED", "TIMED_OUT", "RETURN"),
                                                     ("SIP_AUTO_FILED", "SYSTEM_FILED", None)])
async def test_an_unfinished_review_is_closed_and_leaves_the_open_queue(outcome, status, decision):
    import asyncpg

    item = str(uuid.uuid4())
    workflow = f"cts-humanreview-kbl-{item}"
    conn = await asyncpg.connect("postgresql://yugabyte:yugabyte@localhost:15433/yugabyte")
    tx = conn.transaction()
    await tx.start()
    try:
        review_id = await review_queue.open_item(
            conn, bank_id="kbl", direction="INWARD", instrument_id=item, workflow_id=workflow, parent_workflow_id="p",
            escalation_reason="r", context_bundle={}, review_deadline_at=dt.datetime.now(dt.timezone.utc))
        close = dict(bank_id="kbl", workflow_id=workflow, outcome=outcome, decision="RETURN", notes="STOP_PAYMENT")
        assert await review_queue.close_unreviewed(conn, **close)
        assert not await review_queue.close_unreviewed(conn, **close)   # already closed
        row = await conn.fetchrow("SELECT status, reviewer_decision FROM cts.human_review_items WHERE review_id = $1",
                                  review_id)
        assert (row["status"], row["reviewer_decision"]) == (status, decision)
    finally:
        await tx.rollback()
        await conn.close()


def test_return_reasons_say_when_a_review_timed_out():
    assert "'REVIEW_TIMED_OUT'" in rs.REPORTS["return-reasons"].sql
