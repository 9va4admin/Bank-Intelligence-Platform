"""
record_drawee_name — inward Drawee Name from the account-number lookup in CBS.

The drawee name shown to an inward reviewer must come from the bank's own account record,
never from OCR of the cheque face. Decision (2026-12-04, bank owner, replaces 2026-10-13): the name is
encrypted at rest (shared/crypto envelope, the bank's chosen key) and decrypted only when shown on screen.
Without the key service nothing is stored - never plain text.

It is deliberately NOT returned in the activity result: workflow history is not a place for
customer names. A failed lookup degrades to "no name" and never changes the cheque decision.
"""
from __future__ import annotations

from typing import Any, Optional

import structlog
from pydantic import BaseModel, ConfigDict

from shared.cbs_connector.exceptions import AccountNotFoundError
from shared.crypto.envelope import FieldContext
from shared.crypto.providers import KeyServiceUnavailable
from shared.observability.otel_setup import get_tracer
from shared.utils.instrument_uuid import to_instrument_uuid

log = structlog.get_logger()
tracer = get_tracer(__name__)


class DraweeNameInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    account_number: str
    bank_id: str
    instrument_id: str


class DraweeNameResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    stored: bool
    reason: Optional[str] = None


_PAYEE_SQL = """
INSERT INTO cts.outward_payee_name (bank_id, instrument_id, payee_name_enc)
VALUES ($1, $2, $3)
ON CONFLICT (bank_id, instrument_id) DO UPDATE SET payee_name_enc = EXCLUDED.payee_name_enc, payee_name = NULL
""".strip()

_SQL = """
INSERT INTO cts.inward_drawee_name (bank_id, instrument_id, drawee_name_enc)
VALUES ($1, $2, $3)
ON CONFLICT (bank_id, instrument_id) DO UPDATE SET drawee_name_enc = EXCLUDED.drawee_name_enc, drawee_name = NULL
""".strip()


async def _lookup_and_store(account_number, bank_id, instrument_id, cbs_connector, db_conn, sql, key, span_name, cipher, table, column) -> DraweeNameResult:
    with tracer.start_as_current_span(span_name) as span:
        span.set_attribute("bank_id", bank_id)
        span.set_attribute("instrument_id", instrument_id)
        try:
            info = await cbs_connector.get_account_info(account_number, bank_id)
        except AccountNotFoundError:
            return DraweeNameResult(stored=False, reason="ACCOUNT_NOT_FOUND")
        except Exception as exc:
            log.warning("holder_name.cbs_unavailable", bank_id=bank_id, instrument_id=instrument_id, error=str(exc))
            return DraweeNameResult(stored=False, reason="CBS_UNAVAILABLE")

        name = (info.holder_name or "").strip()
        if not name:
            return DraweeNameResult(stored=False, reason="NO_NAME")
        if db_conn is None:
            return DraweeNameResult(stored=False, reason="DB_UNAVAILABLE")
        blob = None
        if cipher is not None:
            try:
                blob = await cipher.encrypt(name.encode(), FieldContext(
                    bank_id=bank_id, table=table, column=column, record_id=str(key)))
            except KeyServiceUnavailable as exc:
                log.warning("holder_name.key_service_down", bank_id=bank_id, instrument_id=instrument_id, error=str(exc))
        if blob is None:
            log.warning("holder_name.key_unavailable", bank_id=bank_id, instrument_id=instrument_id)
            return DraweeNameResult(stored=False, reason="KEY_UNAVAILABLE")
        try:
            await db_conn.execute(sql, bank_id, key, blob)
        except Exception as exc:
            log.warning("holder_name.db_error", bank_id=bank_id, instrument_id=instrument_id, error=str(exc))
            return DraweeNameResult(stored=False, reason="DB_ERROR")
        return DraweeNameResult(stored=True)


_ACCOUNT_SQL = """
INSERT INTO cts.instrument_account (bank_id, instrument_id, account_enc)
VALUES ($1, $2, $3)
ON CONFLICT (bank_id, instrument_id) DO UPDATE SET account_enc = EXCLUDED.account_enc
""".strip()


async def _keep_account_number(inp: DraweeNameInput, db_conn: Any, cipher: Any) -> None:
    """Full account number, encrypted, for the reviewer to confirm. Best-effort and independent of CBS."""
    if db_conn is None or cipher is None or not inp.account_number:
        return
    try:
        blob = await cipher.encrypt(inp.account_number.encode(), FieldContext(
            bank_id=inp.bank_id, table="cts.instrument_account", column="account_number", record_id=inp.instrument_id))
        await db_conn.execute(_ACCOUNT_SQL, inp.bank_id, inp.instrument_id, blob)
    except Exception as exc:   # type only: the message could carry values
        log.warning("account_number.not_kept", bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                    error=type(exc).__name__)


async def record_drawee_name(inp: DraweeNameInput, cbs_connector: Any, db_conn: Any = None, cipher: Any = None) -> DraweeNameResult:
    await _keep_account_number(inp, db_conn, cipher)
    return await _lookup_and_store(inp.account_number, inp.bank_id, inp.instrument_id, cbs_connector, db_conn,
                                   _SQL, to_instrument_uuid(inp.bank_id, inp.instrument_id), "activity.record_drawee_name", cipher,
                                   "cts.inward_drawee_name", "drawee_name")


class PayeeNameInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    payee_account_number: str     # the deposit-slip / rear-image account the cheque is credited to
    bank_id: str
    instrument_id: str


async def record_payee_name(inp: PayeeNameInput, cbs_connector: Any, db_conn: Any = None, cipher: Any = None) -> DraweeNameResult:
    """Outward Payee Name: holder of the payee (deposit-slip) account per CBS. Same encryption
    and degradation rules as the inward drawee name; keyed by the text instrument_id."""
    return await _lookup_and_store(inp.payee_account_number, inp.bank_id, inp.instrument_id, cbs_connector, db_conn,
                                   _PAYEE_SQL, inp.instrument_id, "activity.record_payee_name", cipher,
                                   "cts.outward_payee_name", "payee_name")
