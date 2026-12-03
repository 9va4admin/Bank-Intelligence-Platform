import inspect

from modules.cts.outward_extracted import build_extracted_fields


def test_values_are_masked_or_bucketed():
    out = build_extracted_fields(payee="Premier Trading", amount_figures="1,25,000/-", date="03-12-2026",
                                 micr_line="104220 400999001 000062 31", account_number="123456780062")
    assert out == {"date": "03-12-2026", "payee": "P***", "amount_figures": "₹[1L-5L]",
                   "micr": "104220 400999001", "bank_micr": "400999001", "account_suffix": "****0062"}
    assert "Premier" not in str(out) and "12345678" not in str(out) and "25,000" not in str(out)


def test_missing_values_are_left_out_not_invented():
    assert build_extracted_fields() == {}
    assert build_extracted_fields(amount_figures="illegible", micr_line="12") == {}


def test_workflow_passes_extracted_fields_to_the_event_record():
    from modules.cts.workflows.outward_scan_workflow import OutwardScanWorkflow
    src = inspect.getsource(OutwardScanWorkflow)
    assert "extracted_fields=self._extracted" in src
    assert src.count("self._extracted = build_extracted_fields(") == 2   # drop-folder and scanner paths


def test_event_writer_stores_the_column():
    from modules.cts.workflows.activities.outward_scan_activities import record_outward_scan_event, RecordScanEventInput
    assert "extracted_fields" in RecordScanEventInput.model_fields
    assert "extracted_fields" in inspect.getsource(record_outward_scan_event)


def test_queue_api_returns_the_column():
    from apps.api.routers import cts_outward_data as r
    assert "extracted_fields" in r.SQL_MAKER_QUEUE
    assert "extracted_fields" in r.OutwardQueueItem.model_fields
    assert r._json_object('{"date": "x"}') == {"date": "x"}
    assert r._json_object(None) is None and r._json_object("junk") is None
