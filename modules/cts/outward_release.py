"""Release of a held outward cheque after Human Review.

A cheque that outward processing holds has no instrument record, so it is in no lot. What is needed to create one is
kept encrypted (cts.outward_held). The reviewer's approval, with any corrected values, creates the record and puts the
cheque in a lot; one that missed its session cut-off is carried forward to the next. A duplicate is never released.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict

from modules.cts.outward_sessions import _tz, next_cutoff
from modules.cts.workflows.activities.persist_outward_instrument import (
    PersistOutwardInstrumentInput, parse_micr, persist_outward_instrument_row)
from shared.crypto.envelope import FieldContext
from shared.messages import get_message
from shared.utils.cheque_amount import parse_amount_figures
from shared.utils.instrument_uuid import to_instrument_uuid
from shared.utils.masking import mask_amount

# The outcomes that put a scanned cheque in front of Human Review (the maker queue lists the same ones).
HELD_OUTCOMES = ("HUMAN_REVIEW", "MISMATCH_HELD", "CTS_REJECTED", "WORKFLOW_ERROR")
_DUPLICATE = "DUPLICATE_CHEQUE"
SQL_IS_HELD = "SELECT 1 AS held FROM cts.outward_held WHERE bank_id=$1 AND instrument_id=$2 AND status='HELD'"


class Corrections(BaseModel):
    """Values the reviewer typed in place of what could not be read."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    micr_line: Optional[str] = None
    amount: Optional[str] = None                # decimal rupees
    cheque_date: Optional[str] = None           # YYYY-MM-DD
    payee_account_number: Optional[str] = None

    def over(self, earlier: "Corrections") -> "Corrections":
        """These values, falling back to the earlier ones (a checker over the maker)."""
        return Corrections(**{**earlier.model_dump(exclude_none=True), **{
            k: v.strip() for k, v in self.model_dump(exclude_none=True).items() if v.strip()}})


@dataclass(frozen=True)
class Held:
    capture: PersistOutwardInstrumentInput
    violation: str
    created_at: float
    corrections: Corrections


@dataclass(frozen=True)
class Plan:
    instrument: PersistOutwardInstrumentInput
    clearing_date: date
    carried_forward: bool


class ReleaseRefused(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(get_message(code))


def _context(bank_id: str, instrument_id: str, column: str) -> FieldContext:
    return FieldContext(bank_id=bank_id, table="cts.outward_held", column=column, record_id=instrument_id)


async def store_held(conn, capture: PersistOutwardInstrumentInput, violation: str, cipher) -> None:
    """Keep what is needed to release the cheque later. Everything read from it is encrypted; only its band is plain."""
    blob = await cipher.encrypt(capture.model_dump_json().encode(),
                                _context(capture.bank_id, capture.instrument_id, "capture"))
    amount = parse_amount_figures(capture.amount_str) if capture.amount_str else None
    await conn.execute(
        "INSERT INTO cts.outward_held (bank_id, instrument_id, branch_id, pu_id, violation, amount_range, capture_enc) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7) ON CONFLICT (bank_id, instrument_id) DO NOTHING",
        capture.bank_id, capture.instrument_id, capture.branch_id, capture.pu_id, violation,
        mask_amount(float(amount)) if amount is not None else None, blob)


async def load_held(conn, bank_id: str, instrument_id: str, cipher) -> Optional[Held]:
    row = await conn.fetchrow(
        "SELECT violation, capture_enc, corrections_enc, EXTRACT(EPOCH FROM created_at)::float8 AS created "
        "FROM cts.outward_held WHERE bank_id=$1 AND instrument_id=$2 AND status='HELD'", bank_id, instrument_id)
    if not row:
        return None
    capture = await cipher.decrypt(bytes(row["capture_enc"]), _context(bank_id, instrument_id, "capture"))
    corrections = Corrections()
    if row["corrections_enc"]:
        raw = await cipher.decrypt(bytes(row["corrections_enc"]), _context(bank_id, instrument_id, "corrections"))
        corrections = Corrections(**json.loads(raw))
    return Held(capture=PersistOutwardInstrumentInput.model_validate_json(capture), violation=row["violation"],
                created_at=float(row["created"]), corrections=corrections)


async def save_corrections(conn, held: Held, corrections: Corrections, cipher) -> None:
    """The maker's corrected values, kept for the checker (or the checker timeout)."""
    bank_id, instrument_id = held.capture.bank_id, held.capture.instrument_id
    blob = await cipher.encrypt(corrections.over(held.corrections).model_dump_json(exclude_none=True).encode(),
                                _context(bank_id, instrument_id, "corrections"))
    await conn.execute("UPDATE cts.outward_held SET corrections_enc=$3 WHERE bank_id=$1 AND instrument_id=$2",
                       bank_id, instrument_id, blob)


def plan_release(held: Held, corrections: Corrections, cfg: dict, now: float) -> Plan:
    """What would be filed, or ReleaseRefused saying what the reviewer still has to give."""
    from modules.cts.workflows.outward_scan_workflow import _STALE_DAYS
    if held.violation == _DUPLICATE:
        raise ReleaseRefused("CTS_OUT_RELEASE_DUPLICATE")
    values = corrections.over(held.corrections)
    changes = {k: v for k, v in {"micr_line": values.micr_line, "amount_str": values.amount,
                                 "cheque_date": values.cheque_date,
                                 "payee_account_number": values.payee_account_number}.items() if v}
    item = held.capture.model_copy(update=changes)
    if not (item.branch_id and item.session_id):
        raise ReleaseRefused("CTS_OUT_RELEASE_NO_BRANCH")
    try:
        micr = parse_micr(item.micr_line, item.cheque_number)
    except ValueError as exc:
        raise ReleaseRefused("CTS_OUT_RELEASE_NEEDS_MICR") from exc
    try:
        amount = Decimal(item.amount_str or "")
    except InvalidOperation as exc:
        raise ReleaseRefused("CTS_OUT_RELEASE_NEEDS_AMOUNT") from exc
    if not amount.is_finite() or amount <= 0:
        raise ReleaseRefused("CTS_OUT_RELEASE_NEEDS_AMOUNT")

    zone = _tz(cfg.get("outward_session_timezone", "Asia/Kolkata"))
    cutoff = next_cutoff(now, cfg)
    clearing_date = datetime.fromtimestamp(cutoff, zone).date()
    try:
        cheque_date = date.fromisoformat(item.cheque_date or "")
    except ValueError as exc:
        raise ReleaseRefused("CTS_OUT_RELEASE_NEEDS_DATE") from exc
    if cheque_date > datetime.fromtimestamp(now, zone).date():
        raise ReleaseRefused("CTS_OUT_RELEASE_POSTDATED")
    if (clearing_date - cheque_date).days > _STALE_DAYS:
        raise ReleaseRefused("CTS_OUT_RELEASE_STALE")
    account = item.payee_account_number or micr.account_field
    if not account or not account.isdigit():
        raise ReleaseRefused("CTS_OUT_RELEASE_NEEDS_ACCOUNT")
    return Plan(instrument=item, clearing_date=clearing_date,
                carried_forward=next_cutoff(held.created_at, cfg) < cutoff)


async def already_presented(conn, plan: Plan) -> bool:
    """The same cheque already in an outward lot under another scan."""
    item = plan.instrument
    micr = parse_micr(item.micr_line, item.cheque_number)
    return bool(await conn.fetchrow(
        "SELECT 1 FROM cts.cheque_instruments WHERE bank_id=$1 AND direction='OUTWARD' AND cheque_number=$2 "
        "AND micr_code=$3 AND instrument_id <> $4 LIMIT 1",
        item.bank_id, micr.cheque_number or item.cheque_number, micr.micr_code,
        to_instrument_uuid(item.bank_id, item.instrument_id)))


async def release(conn, plan: Plan, pepper: str, actor: str) -> str:
    """Create the instrument record in a lot and close the hold. Returns the lot id."""
    item = plan.instrument
    result = await persist_outward_instrument_row(conn, item, pepper, today=plan.clearing_date)
    await conn.execute(
        "UPDATE cts.outward_held SET status='RELEASED', lot_id=$3, clearing_date=$4, carried_forward=$5, "
        "released_by=$6, released_at=now() WHERE bank_id=$1 AND instrument_id=$2",
        item.bank_id, item.instrument_id, result.lot_id, plan.clearing_date, plan.carried_forward, actor)
    await conn.execute(
        "UPDATE cts.outward_scan_events SET outcome='ACCEPTED', lot_id=$3 WHERE bank_id=$1 AND instrument_id=$2",
        item.bank_id, item.instrument_id, result.lot_id)
    return result.lot_id


async def mark_returned(conn, bank_id: str, instrument_id: str, actor: str) -> None:
    await conn.execute(
        "UPDATE cts.outward_held SET status='RETURNED', released_by=$3, released_at=now() "
        "WHERE bank_id=$1 AND instrument_id=$2 AND status='HELD'", bank_id, instrument_id, actor)
