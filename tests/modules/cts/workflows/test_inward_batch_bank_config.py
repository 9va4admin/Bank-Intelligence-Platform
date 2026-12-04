"""Cheques ingested from a batch file must run with the bank's settings, not the built-in defaults."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from modules.cts.workflows import inward_batch_workflow as wf_module

_ITEM = dict(item_seq_no="00000000000001", iet_deadline=2_000_000_000.0, pps_flag="N", micr_line="1", drawee_ifsc="KBLX0000001",
             drawee_account="900000000011", amount_paise=100, presenting_bank_rout_no="055005000",
             front_bw_ds_offset=0, front_bw_image_offset=0, front_bw_image_length=1, back_bw_ds_offset=0,
             back_bw_image_offset=0, back_bw_image_length=1, front_gray_ds_offset=0, front_gray_image_offset=0,
             front_gray_image_length=1)


async def _run_batch(config_result):
    async def activity(name, *args, **kwargs):
        name = name if isinstance(name, str) else name.__name__
        if name == "load_cheque_workflow_config":
            if isinstance(config_result, Exception):
                raise config_result
            return config_result
        return {
            "parse_inward_batch": SimpleNamespace(parse_error=None, items=[_ITEM], cibf_bytes_key="k"),
            "upload_instrument_images": SimpleNamespace(uploaded=True, front_bw_key="f", back_bw_key="b", front_gray_key="g"),
            "insert_inward_instrument": SimpleNamespace(inserted=True, instrument_id="i1", amount_range="STANDARD"),
        }.get(name)

    child = AsyncMock()
    with patch.object(wf_module.workflow, "execute_activity", side_effect=activity), \
         patch.object(wf_module.workflow, "start_child_workflow", child), \
         patch.object(wf_module.workflow, "patched", MagicMock(return_value=True)):
        await wf_module.InwardBatchIngestionWorkflow().run(wf_module.InwardBatchInput(
            batch_id="B", bank_id="kbl", session_id="S", clearing_date="2026-12-04",
            pxf_minio_key="p", cxf_minio_key="c", cibf_minio_key="i"))
    return child.call_args.kwargs["args"][0]


@pytest.mark.asyncio
async def test_each_cheque_is_started_with_the_banks_settings():
    started = await _run_batch({"maker_checker_enabled": True, "stp_auto_confirm_threshold": 0.95})
    assert started.cts_config == {"maker_checker_enabled": True, "stp_auto_confirm_threshold": 0.95}


@pytest.mark.asyncio
async def test_cheques_are_still_processed_when_settings_cannot_be_read():
    from temporalio.exceptions import ActivityError

    failure = ActivityError("x", scheduled_event_id=1, started_event_id=2, identity="t", activity_type="load",
                            activity_id="1", retry_state=None)
    assert (await _run_batch(failure)).cts_config == {}


@pytest.mark.asyncio
async def test_the_activity_reads_the_banks_workflow_thresholds():
    from modules.cts.worker_activities import BoundCTSActivities

    config = SimpleNamespace(get_workflow_thresholds=AsyncMock(return_value={"maker_checker_enabled": True}))
    result = await BoundCTSActivities.load_cheque_workflow_config(SimpleNamespace(_config_service=config), "kbl")
    assert result == {"maker_checker_enabled": True}
    config.get_workflow_thresholds.assert_awaited_once_with("kbl")
