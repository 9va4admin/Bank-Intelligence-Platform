"""A suspended sub-member bank's cheque is never confirmed or returned by the system: the sponsor's reviewers decide."""
import time
import uuid
from unittest.mock import AsyncMock

import pytest
from temporalio import activity
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from tests.modules.cts.workflows.test_cheque_workflow_inward_ocr import (
    _BASE_ACTIVITIES, _ocr_fake_proceed, temporal_env,  # noqa: F401 - fixture
)


async def _run(env, suspended):
    from modules.cts.workflows.cheque_workflow import ChequeProcessingWorkflow, ChequeWorkflowInput
    from modules.cts.workflows.feedback_workflow import FeedbackEmitWorkflow
    from modules.cts.workflows.human_review_workflow import HumanReviewWorkflow
    from modules.cts.workflows.iet_watchdog_workflow import IETWatchdogWorkflow

    seen = []

    @activity.defn(name="check_sub_member_suspension")
    async def check(inp):
        seen.append(inp)
        if isinstance(suspended, Exception):
            raise suspended
        return {"suspended": suspended, "sub_member_id": "smpl-1" if suspended else None}

    queue, instrument = f"tq-{uuid.uuid4()}", f"SMB-{uuid.uuid4().hex[:8]}"
    async with Worker(env.client, task_queue=queue,
                      workflows=[ChequeProcessingWorkflow, IETWatchdogWorkflow, HumanReviewWorkflow, FeedbackEmitWorkflow],
                      activities=[_ocr_fake_proceed, check, *_BASE_ACTIVITIES],
                      workflow_runner=UnsandboxedWorkflowRunner()):
        result = await env.client.execute_workflow(
            ChequeProcessingWorkflow.run,
            ChequeWorkflowInput(
                instrument_id=instrument, bank_id="saraswat-coop", image_url="minio://cts/inward/x.tiff",
                account_number="12340000005678", cheque_number="000099", presented_amount=75000.0,
                presented_payee="Suresh Patil", iet_deadline=time.time() + 3600, ngch_ifsc="SRCB0000001",
                cts_config={"stp_mode": "FULL_STP"}),
            id=f"cts-saraswat-coop-{instrument}", task_queue=queue)
    return result, seen


@pytest.mark.asyncio
async def test_a_suspended_banks_cheque_goes_to_human_review(temporal_env):  # noqa: F811
    result, seen = await _run(temporal_env, True)
    assert result.decision == "HUMAN_REVIEW"
    assert "sub_member_suspended: smpl-1" in result.rationale
    assert seen[0]["ifsc"] == "SRCB0000001"


@pytest.mark.asyncio
async def test_other_cheques_are_decided_as_before(temporal_env):  # noqa: F811
    result, _ = await _run(temporal_env, False)
    assert result.decision == "STP_CONFIRM"


@pytest.mark.asyncio
async def test_a_failed_check_does_not_stop_clearing(temporal_env):  # noqa: F811
    result, _ = await _run(temporal_env, RuntimeError("down"))
    assert result.decision == "STP_CONFIRM"


@pytest.mark.asyncio
async def test_the_lookup_reports_only_an_inactive_match():
    from modules.cts.workflows.activities.sub_member_suspension import check_sub_member_suspension

    inp = {"bank_id": "b", "instrument_id": "i", "sort_code": "400123001", "ifsc": "SMPL0000001"}
    for row, expected in (({"sub_member_id": "s1", "is_active": False}, {"suspended": True, "sub_member_id": "s1"}),
                          ({"sub_member_id": "s1", "is_active": True}, {"suspended": False, "sub_member_id": "s1"}),
                          (None, {"suspended": False, "sub_member_id": None})):
        db = AsyncMock()
        db.fetchrow.return_value = row
        assert await check_sub_member_suspension(inp, db=db) == expected
        assert db.fetchrow.await_args.args[1:] == ("b", "400123001", "SMPL")


def test_the_worker_registers_the_check():
    from pathlib import Path
    assert 'name="check_sub_member_suspension"' in Path("modules/cts/worker_activities.py").read_text(encoding="utf-8")
    assert "self.check_sub_member_suspension" in Path("modules/cts/worker_activities.py").read_text(encoding="utf-8")
    assert "check_sub_member_suspension," in Path("modules/cts/worker.py").read_text(encoding="utf-8")
