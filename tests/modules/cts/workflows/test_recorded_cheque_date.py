"""The cheque date written to the record must be one the reading is sure of; otherwise it stays blank."""
from datetime import date
from types import SimpleNamespace

from modules.cts.workflows.cheque_workflow import _recorded_cheque_date


def test_a_confident_date_is_recorded():
    assert _recorded_cheque_date(SimpleNamespace(date="04-12-2026", low_confidence_fields=["payee"])) == date(2026, 12, 4)


def test_a_low_confidence_date_is_not_recorded():
    assert _recorded_cheque_date(SimpleNamespace(date="04-12-2026", low_confidence_fields=["date", "payee"])) is None


def test_no_date_read_records_nothing():
    assert _recorded_cheque_date(SimpleNamespace(date=None, low_confidence_fields=[])) is None
