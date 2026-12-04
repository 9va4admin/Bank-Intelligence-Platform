"""Six gaps found by a live maker-checker run: what was decided, and by whom, must be on the record."""
import datetime as dt
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from modules.cts import instrument_record, report_service as rs, review_queue
from modules.cts.consumers import human_review_consumer as consumer


class _Conn:
    def __init__(self, review_id=7):
        self.calls = []
        self.review_id = review_id

    def transaction(self):
        tx = MagicMock()
        tx.__aenter__ = AsyncMock(return_value=None)
        tx.__aexit__ = AsyncMock(return_value=False)
        return tx

    async def fetchval(self, sql, *args):
        self.calls.append((" ".join(sql.split()), args))
        return self.review_id

    async def fetchrow(self, sql, *args):
        self.calls.append((" ".join(sql.split()), args))
        return {"review_id": self.review_id, "review_level": 2} if self.review_id else None

    async def execute(self, sql, *args):
        self.calls.append((" ".join(sql.split()), args))


# 1. the maker's decision is saved
@pytest.mark.asyncio
async def test_the_makers_decision_is_written_to_the_review_history():
    conn = _Conn()
    assert await review_queue.record_maker_decision(conn, bank_id="kbl", direction="INWARD", instrument_ref="i1",
                                                    decision="RETURN", reviewer_id="maker1", notes="STOP_PAYMENT")
    sql, args = conn.calls[-1]
    assert "human_review_history" in sql
    assert args[:4] == (7, "kbl", "MAKER_DECIDED", "maker1")
    assert '"decision": "RETURN"' in args[4]


@pytest.mark.asyncio
async def test_no_open_item_records_no_maker_decision():
    conn = _Conn(review_id=None)
    assert not await review_queue.record_maker_decision(conn, bank_id="kbl", direction="INWARD", instrument_ref="i1",
                                                        decision="RETURN", reviewer_id="m", notes="x")
    assert len(conn.calls) == 1


@pytest.mark.asyncio
async def test_the_validation_stage_raises_the_level_of_the_review_item(monkeypatch):
    seen = {}

    async def escalate(conn, **kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(review_queue, "escalate", escalate)
    monkeypatch.setattr(consumer, "open_item", AsyncMock())
    db = MagicMock()
    db.acquire.return_value.__aenter__ = AsyncMock(return_value=_Conn())
    db.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    from modules.cts.allocation.lock_service import LockService
    for name, value in (("get_item_meta", {}), ("update_item_meta", None), ("force_release", None)):
        monkeypatch.setattr(LockService, name, AsyncMock(return_value=value))
    redis = AsyncMock()
    envelope = SimpleNamespace(bank_id="kbl", event_type="CTS_HUMAN_REVIEW_REQUIRED", payload={
        "instrument_id": "i1", "workflow_id": "cts-kbl-i1", "stage": "VALIDATION", "maker_id": "m"})
    await consumer.handle_human_review_event(envelope, db=db, redis=redis)
    assert seen["workflow_id"] == "cts-humanreview-kbl-i1"


# 2. the maker-checker report covers inward cheques
def test_the_maker_checker_report_includes_inward_reviews():
    sql = rs.REPORTS["maker-checker"].sql
    assert "MAKER_DECIDED" in sql and "outward_review_stage" in sql and "UNION ALL" in sql


# 3. the reviewer's name
@pytest.mark.asyncio
async def test_a_decision_names_the_reviewer_on_the_item():
    conn = _Conn()
    await review_queue.decide_by_instrument(conn, bank_id="kbl", direction="INWARD", instrument_ref="i1",
                                            decision="CONFIRM", reviewer_id="rev2", notes="ok")
    sql, args = conn.calls[0]
    assert "assigned_reviewer_id" in sql and "rev2" in args


@pytest.mark.asyncio
async def test_claiming_a_cheque_records_who_and_when():
    conn = _Conn()
    assert await review_queue.assign_by_instrument(conn, bank_id="kbl", direction="INWARD", instrument_ref="i1",
                                                   reviewer_id="rev1")
    assert "assigned_at=now()" in conn.calls[0][0]
    assert conn.calls[-1][1][2:4] == ("ASSIGNED", "rev1")


def test_productivity_counts_every_person_who_decided():
    sql = rs.REPORTS["review-productivity"].sql
    assert "human_review_history" in sql and "MAKER_DECIDED" in sql and "DECIDED" in sql


# 4. the reviewer's return reason
def test_return_reasons_show_the_reviewers_reason_code_never_free_text():
    sql = rs.REPORTS["return-reasons"].sql
    assert "reviewer_notes" in sql and "'^[A-Z0-9_]+$'" in sql
    built, _ = rs.build_query(rs.REPORTS["return-reasons"], SimpleNamespace(
        bank_id="kbl", bank_type=None, role=None, pu_ids=[], branch_ids=[], user_id="u"),
        date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 1, 2),
        settings=rs.Settings(timezone="Asia/Kolkata", near_miss_minutes=15, fraud_threshold=0.7, custody_hold_days=2))
    assert "$1" in built


# 5. status after filing
@pytest.mark.asyncio
async def test_a_filed_cheque_is_marked_filed():
    assert "status = 'FILED'" in instrument_record._RECORD_FILING_SQL


def test_a_late_queue_message_cannot_move_a_filed_cheque_back_to_review():
    assert "filed_at IS NULL" in consumer._UPDATE_STATUS_SQL


# 6. one "created" entry
@pytest.mark.asyncio
async def test_opening_the_same_item_again_adds_no_second_created_entry():
    conn = _Conn()
    await review_queue.open_item(conn, bank_id="kbl", direction="INWARD", instrument_id="i1", workflow_id="w",
                                 parent_workflow_id="p", escalation_reason="r", context_bundle={},
                                 review_deadline_at=dt.datetime.now(dt.timezone.utc))
    assert "WHERE NOT EXISTS" in conn.calls[-1][0]
