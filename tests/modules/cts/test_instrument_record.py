"""What happened to an inward cheque is written back to its row: filing time, final decision, deadline breach."""
import pytest

from modules.cts.instrument_record import link_branch, record_filing
from modules.cts.workflows.activities.ngch_filer import NGCHFilerInput

UUID = "0874aed7-fa72-4521-bd07-0b61d7fe6c7a"


class _Conn:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    async def execute(self, sql, *args):
        if self.fail:
            raise RuntimeError("down")
        self.calls.append((sql, args))


@pytest.mark.asyncio
async def test_filing_saves_time_decision_reference_and_breach():
    conn = _Conn()
    assert await record_filing(conn, "kbl", UUID, "RETURN", "ACK1") is True
    sql, args = conn.calls[0]
    for column in ("filed_at", "final_decision", "ngch_acknowledgement_id", "iet_breached", "decision_recorded_at"):
        assert column in sql
    assert "iet_deadline" in sql and "direction = 'INWARD'" in sql and "filed_at IS NULL" in sql
    assert {"kbl", "RETURN", "ACK1"} <= set(args)


@pytest.mark.asyncio
async def test_recording_never_raises():
    assert await record_filing(_Conn(fail=True), "kbl", UUID, "CONFIRM", "A") is False
    assert await link_branch(_Conn(fail=True), "kbl", UUID) is False
    assert await record_filing(None, "kbl", UUID, "CONFIRM", "A") is False


@pytest.mark.asyncio
async def test_worker_records_the_filing_after_ngch_accepts_it(monkeypatch):
    import contextlib
    from modules.cts import worker_activities
    from modules.cts.workflows.activities import ngch_filer

    async def filed(inp, **_):
        return ngch_filer.NGCHFilerResult(acknowledgement_id="ACK9", status="OK", filed_decision=inp.decision)

    monkeypatch.setattr(ngch_filer, "file_to_ngch", filed)
    conn = _Conn()

    class _Pool:
        @contextlib.asynccontextmanager
        async def acquire(self):
            yield conn

    bound = worker_activities.BoundCTSActivities.__new__(worker_activities.BoundCTSActivities)
    bound._db_pool, bound._ngch_adapter, bound._event_producer = _Pool(), None, None
    result = await bound.file_to_ngch(NGCHFilerInput(instrument_id=UUID, bank_id="kbl", workflow_id="w", decision="CONFIRM"))
    assert result.acknowledgement_id == "ACK9" and "ACK9" in conn.calls[0][1]
