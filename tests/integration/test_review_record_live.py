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
