"""Persist the terminal CTS agent decision to cts.agent_decisions.

Stores every decision outcome, scoring signals, OCR provenance, and timing so
the operations team and MLflow pipelines can audit and retrain from production
decisions without querying the immutable Immudb audit trail.

Column 'shap_values' and 'ocr_engines_used' are stored as JSON text; all
other fields are native types. 'processing_duration_ms' is computed here
from (completed_at − started_at) to keep the INSERT idempotent.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone
from typing import Any, List, Optional

import structlog
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict

from temporalio import activity

from shared.utils.instrument_uuid import to_instrument_uuid
log = structlog.get_logger()
_pylog = logging.getLogger(__name__)  # stdlib sink so pytest caplog can capture warnings
tracer = trace.get_tracer(__name__)


class PersistDecisionInput(BaseModel):
    model_config = ConfigDict(frozen=True)

    instrument_id: str
    bank_id: str
    workflow_id: str
    decision: str
    decision_reason: str
    fraud_score: float
    shap_values: dict
    processing_started_at: float
    processing_completed_at: float
    ocr_confidence: Optional[float] = None
    alteration_detected: bool = False
    signature_match_score: float = 0.0
    signature_verdict: str = "UNKNOWN"
    pps_checked: bool = False
    pps_verdict: str = "UNKNOWN"
    cbs_balance_status: str = "UNKNOWN"
    degraded_mode: bool = False
    ocr_engines_used: List[str] = []
    indic_ocr_kill_switch_active: bool = False
    instrument_category: str = "CHEQUE"   # "CHEQUE" | "DEMAND_DRAFT" — from ocr_extract
    iet_margin_seconds: int = 0
    steps_digest: Optional[dict] = None
    registry_version: Optional[str] = None
    cheque_date: Optional[str] = None     # ISO date read off the cheque


class PersistDecisionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    success: bool


_SQL = """
INSERT INTO cts.agent_decisions (
    instrument_id, bank_id, workflow_id, decision, decision_reason,
    fraud_score, shap_values, processing_started_at, processing_completed_at,
    processing_duration_ms, ocr_confidence, alteration_detected,
    signature_match_score, signature_verdict, pps_checked, pps_verdict,
    cbs_balance_status, degraded_mode, ocr_engines_used,
    indic_ocr_kill_switch_active, instrument_category, iet_margin_seconds,
    steps_digest, registry_version, pu_id, smb_id
) VALUES (
    $1, $2, $3, $4, $5,
    $6, $7, $8, $9,
    $10, $11, $12,
    $13, $14, $15, $16,
    $17, $18, $19,
    $20, $21, $22,
    $23, $24,
    (SELECT pu_id::text FROM cts.cheque_instruments WHERE bank_id = $2 AND instrument_id = $1 LIMIT 1),
    (SELECT sub_member_id::text FROM cts.cheque_instruments WHERE bank_id = $2 AND instrument_id = $1 LIMIT 1)
)
ON CONFLICT (workflow_id) DO NOTHING
""".strip()


_OUTCOME_SQL = """
UPDATE cts.cheque_instruments
   SET decision_outcome = $3, fraud_score = $4, cheque_date = COALESCE($5, cheque_date)
 WHERE instrument_id = $1 AND bank_id = $2
""".strip()


@activity.defn(name="persist_agent_decision")
async def persist_agent_decision(
    inp: PersistDecisionInput,
    db_conn: Any = None,
) -> PersistDecisionResult:
    with tracer.start_as_current_span("activity.persist_agent_decision") as span:
        span.set_attribute("bank_id", inp.bank_id)
        span.set_attribute("decision", inp.decision)

        if db_conn is None:
            _pylog.warning("persist_agent_decision db_conn unavailable for %s", inp.workflow_id)
            log.warning(
                "persist_agent_decision.db_conn_unavailable",
                bank_id=inp.bank_id,
                workflow_id=inp.workflow_id,
            )
            return PersistDecisionResult(success=False)

        duration_ms = round((inp.processing_completed_at - inp.processing_started_at) * 1000)
        started_dt = datetime.fromtimestamp(inp.processing_started_at, tz=timezone.utc)
        completed_dt = datetime.fromtimestamp(inp.processing_completed_at, tz=timezone.utc)

        # Normalise ocr_engines_used: Temporal may deliver as JSON string or list
        _raw_engines = inp.ocr_engines_used
        if isinstance(_raw_engines, str):
            _engines: list = json.loads(_raw_engines) if _raw_engines else []
        elif _raw_engines is None:
            _engines = []
        else:
            _engines = list(_raw_engines)

        try:
            await db_conn.execute(
                _SQL,
                to_instrument_uuid(inp.bank_id, inp.instrument_id),   # UUID column
                inp.bank_id,
                inp.workflow_id,
                inp.decision,
                inp.decision_reason,
                inp.fraud_score,
                json.dumps(inp.shap_values),
                started_dt,
                completed_dt,
                duration_ms,
                inp.ocr_confidence,
                inp.alteration_detected,
                inp.signature_match_score,
                inp.signature_verdict,
                inp.pps_checked,
                inp.pps_verdict,
                inp.cbs_balance_status,
                inp.degraded_mode,
                json.dumps(_engines),                                  # JSONB column needs a JSON string
                inp.indic_ocr_kill_switch_active,
                inp.instrument_category,
                inp.iet_margin_seconds,
                json.dumps(inp.steps_digest) if inp.steps_digest is not None else None,
                inp.registry_version,
            )
        except Exception as exc:
            log.warning(
                "persist_agent_decision.db_error",
                bank_id=inp.bank_id,
                workflow_id=inp.workflow_id,
                error=str(exc),
            )
            return PersistDecisionResult(success=False)

        try:
            await db_conn.execute(
                _OUTCOME_SQL, to_instrument_uuid(inp.bank_id, inp.instrument_id), inp.bank_id, inp.decision,
                inp.fraud_score, date.fromisoformat(inp.cheque_date) if inp.cheque_date else None,
            )
        except Exception as exc:   # the decision itself is stored; only the cheque row lags
            log.warning("persist_agent_decision.cheque_row_not_updated", bank_id=inp.bank_id,
                        workflow_id=inp.workflow_id, error=str(exc))

        log.info(
            "persist_agent_decision.stored",
            bank_id=inp.bank_id,
            workflow_id=inp.workflow_id,
            decision=inp.decision,
            duration_ms=duration_ms,
        )
        return PersistDecisionResult(success=True)
