"""A held outward cheque is released into a lot by Human Review: corrected values, refusals, carry-forward."""
from datetime import datetime, timedelta, timezone

import pytest

from modules.cts import outward_release as rel
from modules.cts.workflows.activities.persist_outward_instrument import PersistOutwardInstrumentInput

IST = timezone(timedelta(hours=5, minutes=30))
CFG = {"outward_session_cutoffs": ["14:30"], "outward_session_timezone": "Asia/Kolkata"}
MORNING = datetime(2026, 12, 5, 11, 0, tzinfo=IST).timestamp()
EVENING = datetime(2026, 12, 5, 18, 0, tzinfo=IST).timestamp()


class Cipher:
    async def encrypt(self, data, ctx):
        return b"enc:" + data[::-1]

    async def decrypt(self, blob, ctx):
        return blob[4:][::-1]


def capture(**changes):
    values = dict(bank_id="kbl", instrument_id="I1", scan_id="S1", bank_ifsc="KARB0000001", session_id="SES-1",
                  branch_id="B1", micr_line="123456 575052001", cheque_number="123456", amount_str="500.00",
                  cheque_date="2026-12-01", image_front_url="s3://b/f", image_rear_url="s3://b/r",
                  payee_account_number="1234567890")
    values.update(changes)
    return PersistOutwardInstrumentInput(**values)


def held(violation="PAYEE_NAME_MISMATCH", created=MORNING, **changes):
    return rel.Held(capture=capture(**changes), violation=violation, created_at=created, corrections=rel.Corrections())


def refusal(item, corrections=None, now=MORNING):
    with pytest.raises(rel.ReleaseRefused) as info:
        rel.plan_release(item, corrections or rel.Corrections(), CFG, now)
    return info.value.code


def test_a_complete_held_cheque_goes_to_the_current_session():
    plan = rel.plan_release(held(), rel.Corrections(), CFG, MORNING)
    assert (plan.instrument.amount_str, str(plan.clearing_date), plan.carried_forward) == ("500.00", "2026-12-05", False)


def test_a_cheque_that_missed_its_cutoff_is_carried_forward():
    plan = rel.plan_release(held(), rel.Corrections(), CFG, EVENING)
    assert (str(plan.clearing_date), plan.carried_forward) == ("2026-12-06", True)


def test_reviewer_corrections_replace_the_captured_values():
    item = held("DATE_AMOUNT", amount_str=None, cheque_date=None, payee_account_number=None)
    fixed = rel.Corrections(amount="750.50", cheque_date="2026-12-02", payee_account_number="9988776655")
    plan = rel.plan_release(item, fixed, CFG, MORNING)
    assert (plan.instrument.amount_str, plan.instrument.cheque_date, plan.instrument.payee_account_number) == (
        "750.50", "2026-12-02", "9988776655")


def test_a_duplicate_is_never_released():
    assert refusal(held("DUPLICATE_CHEQUE")) == "CTS_OUT_RELEASE_DUPLICATE"


@pytest.mark.parametrize("changes,code", [
    ({"micr_line": "garbage"}, "CTS_OUT_RELEASE_NEEDS_MICR"),
    ({"amount_str": None}, "CTS_OUT_RELEASE_NEEDS_AMOUNT"),
    ({"amount_str": "-1"}, "CTS_OUT_RELEASE_NEEDS_AMOUNT"),
    ({"cheque_date": None}, "CTS_OUT_RELEASE_NEEDS_DATE"),
    ({"cheque_date": "2026-12-09"}, "CTS_OUT_RELEASE_POSTDATED"),
    ({"cheque_date": "2026-08-01"}, "CTS_OUT_RELEASE_STALE"),
    ({"payee_account_number": None}, "CTS_OUT_RELEASE_NEEDS_ACCOUNT"),
    ({"branch_id": None}, "CTS_OUT_RELEASE_NO_BRANCH"),
    ({"session_id": ""}, "CTS_OUT_RELEASE_NO_BRANCH"),
])
def test_a_cheque_that_cannot_be_presented_is_refused_with_the_reason(changes, code):
    assert refusal(held(**changes)) == code


def test_unknown_correction_fields_are_not_accepted():
    with pytest.raises(ValueError):
        rel.Corrections(status="ACCEPTED")


def test_what_is_kept_for_a_held_cheque_is_encrypted():
    import asyncio
    seen = []

    class Conn:
        async def execute(self, sql, *args):
            seen.append(args)
            return "INSERT 0 1"

    asyncio.run(rel.store_held(Conn(), capture(), "PAYEE_NAME_MISMATCH", Cipher()))
    stored = repr(seen[0])
    assert "1234567890" not in stored and "500.00" not in stored


def test_the_workflow_keeps_what_is_needed_to_release_a_held_cheque():
    from pathlib import Path
    workflow = Path("modules/cts/workflows/outward_scan_workflow.py").read_text(encoding="utf-8")
    assert 'workflow.patched("outward-held-capture")' in workflow
    assert "record_outward_held" in Path("modules/cts/worker.py").read_text(encoding="utf-8")
