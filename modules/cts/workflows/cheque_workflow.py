"""
ChequeProcessingWorkflow — main CTS workflow: one cheque, one agent (drawee side).

Workflow ID: cts-{bank_id}-{instrument_id} (deterministic, exactly-once).
IETWatchdogWorkflow spawned as first child before any activity — non-negotiable.

Inward (drawee) activity order:
  ocr_extract → detect_alteration → check_security_features → stop_payment
  → validate_ifsc → pps → detect_signatures → verify_signature
  → fraud → cheque_series → cbs_balance → account_status → decision

Rationale:
  - OCR (GOT-OCR2.0 + IndicOCR) runs FIRST: extracts date, amount, payee, IFSC, MICR.
    Early gates on stale/post-dated date, amount mismatch, IFSC mismatch save the
    120-second Vision LLM call. Multilingual (Devanagari/regional scripts) handled
    by IndicOCR stage 2 — only activates when Indic text detected in payee/amount fields.
  - Vision LLM (Qwen2-VL) SECOND: alteration detection on the full cheque image.
  - account_status separated from cbs_balance: independent step, runs after balance check.
  - Human review topic: smb-scoped when instrument tagged to a sub-member bank.
"""
import re
import time
from datetime import date as _date_type
from datetime import timedelta, datetime
from typing import Any, Callable, Optional

import structlog
from pydantic import BaseModel, ConfigDict, Field
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.workflow import ParentClosePolicy

from modules.cts.sub_member.activities import (
    check_return_rate_shield,
    emit_batch_ledger_update,
    notify_sub_member_return,
)
from shared.utils.masking import mask_amount
from modules.cts.pipeline.models import StepResult, build_digest

log = structlog.get_logger()

# Standard retry policies (defined once — all CTS workflows use these constants)
_AI_ACTIVITY_RETRY = RetryPolicy(
    maximum_attempts=2,
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    non_retryable_error_types=["ValidationError", "IETBreachError"],
)
_CBS_RETRY = RetryPolicy(
    maximum_attempts=3,
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=1.5,
)
_NGCH_FILING_RETRY = RetryPolicy(
    maximum_attempts=3,
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    non_retryable_error_types=["DuplicateFilingError"],
)
_AUDIT_RETRY = RetryPolicy(
    maximum_attempts=0,  # 0 = unlimited in Temporal Python SDK
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(minutes=5),
)

_IET_EMERGENCY_BUFFER_SECONDS = 30

# STP architecture fix (2026-09-23, cts.ocr_multisignal_rescue_enabled): fields whose
# low confidence alone is safe to let through to signature/CBS/fraud corroboration and
# synthesise_decision's own multi-signal soft gate, instead of hard-exiting to
# HUMAN_REVIEW before those signals ever run. Deliberately excludes "date" and
# "amount_figures" — both feed decision.py's HARD auto-return gates (undated/post-
# dated/stale; amount words-vs-figures mismatch), where a wrong OCR reading could file
# an incorrect STP_RETURN. The cheque's actual paid amount is always
# inp.presented_amount (from NGCH), never OCR's reading, so amount_words weakness
# carries no payment-amount risk — it only affects a corroboration signal.
_MULTISIGNAL_RESCUE_FIELDS = frozenset({"payee", "amount_words"})


# ---------------------------------------------------------------------------
# Lightweight early-exit decision stubs (used when workflow short-circuits
# before the main decision activity runs)
# ---------------------------------------------------------------------------

class _EarlyDecision:
    def __init__(self, instrument_id: str, decision: str, rationale: str) -> None:
        self.instrument_id = instrument_id
        self.decision = decision
        self.rationale = rationale
        self.shap_values: dict = {}


def _make_early_human_review(instrument_id: str, reason: str) -> _EarlyDecision:
    return _EarlyDecision(instrument_id, "HUMAN_REVIEW", reason)


def _make_early_stp_return(instrument_id: str, reason: str) -> _EarlyDecision:
    return _EarlyDecision(instrument_id, "STP_RETURN", reason)


# ---------------------------------------------------------------------------
# OCR result parsing helpers (Temporal-safe: pure stdlib, no I/O)
# ---------------------------------------------------------------------------

from shared.utils.cheque_date import parse_cheque_date as _parse_cheque_date  # noqa: E402  (shared inward/outward)
with workflow.unsafe.imports_passed_through():
    from shared.messages import get_message


def _parse_amount_figures(raw: Optional[str]) -> Optional[float]:
    """Parse OCR-extracted amount ('45,000.00', '10,00,000/-', 'Rs. 5,800/-') to float; None if unreadable."""
    from shared.utils.cheque_amount import parse_amount_figures
    amount = parse_amount_figures(raw)
    return float(amount) if amount is not None else None


def _is_duplicate_presentment(exc: BaseException) -> bool:
    """True if a DuplicatePresentmentError is anywhere in the exception's cause chain.

    Temporal wraps an activity's error in an ActivityError ('Activity task failed') and keeps the real
    error type on the cause (ApplicationError.type); checking only the wrapper's name or text silently
    treated every duplicate as an unrelated vault failure and kept processing it."""
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if ("DuplicatePresentmentError" in type(cur).__name__
                or getattr(cur, "type", None) == "DuplicatePresentmentError"
                or "DuplicatePresentmentError" in str(cur)):
            return True
        cur = getattr(cur, "cause", None) or cur.__cause__
    return False


class ChequeWorkflowInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    bank_id: str
    image_url: str
    account_number: str
    cheque_number: str
    presented_amount: float
    presented_payee: str
    iet_deadline: float            # Unix timestamp
    smb_id: Optional[str] = None  # Phase 3: set when instrument is tagged to a sub-member bank
    ngch_ifsc: Optional[str] = None  # IFSC from NGCH presentment metadata (item 3 IFSC cross-check)
    cts_config: dict = Field(default_factory=dict)  # Layer 3 thresholds forwarded to decision
    # Phase D: resolved by the inward ingestion layer using queue_tier.resolve_queue_tier()
    # before the workflow is started; drives Temporal task queue selection.
    queue_tier: str = "standard"  # "standard" | "high_value" | "very_high"


class ChequeWorkflowResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    bank_id: str
    decision: str                  # "STP_CONFIRM" | "STP_RETURN" | "HUMAN_REVIEW"
    rationale: str
    shap_values: Optional[dict[str, Any]] = None
    emergency_iet_filed: bool = False
    sub_member_notified: bool = False
    ledger_updated: bool = False
    # STP ramp fields — set when a STP_CONFIRM is downgraded to HUMAN_REVIEW by stp_mode.
    # The ops workstation uses these to show a quick "Confirm AI Decision" button.
    stp_eligible: bool = False              # True when AI said CONFIRM but mode forced review
    ai_recommendation: Optional[str] = None  # "CONFIRM" when stp_eligible


def _review_memo(inp, instrument_category: str) -> dict:
    """What the reviewer queue shows for a review workflow (read from the workflow memo; masked, never raw PII)."""
    from shared.utils.masking import mask_amount, mask_customer_name
    memo = {
        "instrument_id": inp.instrument_id, "instrument_category": instrument_category, "bank_id": inp.bank_id,
        "account_display": f"****{(inp.account_number or '')[-4:]}",
        "payee_display": mask_customer_name(inp.presented_payee or ""),
        "amount_range": mask_amount(float(inp.presented_amount or 0)),
        "iet_deadline": float(inp.iet_deadline or 0.0),
    }
    if inp.smb_id:
        memo["smb_id"] = inp.smb_id
    return memo


def _recorded_cheque_date(ocr_result):
    """The date to keep on the record: none if the reading of it is not trusted (reports then say so)."""
    if "date" in (ocr_result.low_confidence_fields or []):
        return None
    return _parse_cheque_date(ocr_result.date)


@workflow.defn
class ChequeProcessingWorkflow:
    def __init__(self) -> None:
        self._watchdog_spawned: bool = False
        self._iet_emergency_decision: Optional[str] = None   # set by the IET watchdog once IT has filed

    @workflow.signal
    def iet_emergency_filed(self, decision: str) -> None:
        """The IET watchdog filed an emergency decision at T-30s. From now on this pipeline must neither
        file nor queue a human review for the instrument: the clearing outcome is already settled."""
        self._iet_emergency_decision = decision

    def workflow_id(self, bank_id: str, instrument_id: str) -> str:
        return f"cts-{bank_id}-{instrument_id}"

    def iet_watchdog_id(self, bank_id: str, instrument_id: str) -> str:
        return f"cts-iet-{bank_id}-{instrument_id}"

    def human_review_topic(self, bank_id: str, smb_id: Optional[str]) -> str:
        """Return the Kafka human-review topic. SMB-scoped when smb_id is set."""
        if smb_id:
            return f"cts.human.review.{bank_id}.{smb_id}"
        return f"cts.human.review.{bank_id}"

    @workflow.run
    async def run(self, inp: ChequeWorkflowInput) -> ChequeWorkflowResult:
        """Production Temporal entry point — Phase 3 drawee inward processing."""
        from modules.cts.workflows.activities.alteration import (
            AlterationActivityInput, detect_alteration,
        )
        from modules.cts.workflows.activities.stop_payment import (
            StopPaymentActivityInput, check_stop_payment,
        )
        from modules.cts.workflows.activities.pps import (
            PPSActivityInput, lookup_pps,
        )
        from modules.cts.workflows.activities.signature import (
            SignatureActivityInput, verify_signature,
        )
        from modules.cts.workflows.activities.fraud import (
            FraudActivityInput, score_fraud,
        )
        from modules.cts.workflows.activities.cbs import (
            CBSActivityInput, check_cbs_balance, check_account_status,
        )
        from modules.cts.workflows.activities.decision import (
            DecisionInput, synthesise_decision,
        )
        from modules.cts.workflows.activities.drawee_name import DraweeNameInput
        from modules.cts.workflows.activities.ngch_filer import (
            NGCHFilerInput, file_to_ngch,
        )
        from modules.cts.workflows.activities.write_audit import (
            WriteAuditInput, write_audit,
        )
        from modules.cts.workflows.activities.kill_switch_lookup import (
            KillSwitchLookupInput, get_kill_switch_status,
        )
        from modules.cts.workflows.human_review_workflow import (
            HumanReviewInput, HumanReviewWorkflow,
        )
        from modules.cts.workflows.iet_watchdog_workflow import (
            IETWatchdogInput, IETWatchdogWorkflow,
        )
        from modules.cts.kill_switch.vision_ai_kill_switch import (
            KillMode, KillScope, KillSwitchStatus,
        )
        from modules.cts.queue_tier import humanreview_task_queue_for_tier
        from modules.cts.workflows.feedback_workflow import FeedbackEmitWorkflow
        from modules.cts.workflows.feedback_types import FeedbackEmitInput as FeedbackInput

        def _to_kill_switch_status(lookup_result) -> KillSwitchStatus:
            mode = lookup_result["mode"] if isinstance(lookup_result, dict) else lookup_result.mode
            scope = lookup_result["scope"] if isinstance(lookup_result, dict) else lookup_result.scope
            smb_id = lookup_result["smb_id"] if isinstance(lookup_result, dict) else lookup_result.smb_id
            return KillSwitchStatus(
                mode=KillMode(mode),
                scope=KillScope(scope) if scope else None,
                smb_id=smb_id,
            )

        wf_id = self.workflow_id(inp.bank_id, inp.instrument_id)

        # State accumulator — updated by each activity so finalise() can persist
        # a complete row to cts.agent_decisions regardless of which exit path fires.
        _started_at: float = workflow.now().timestamp()
        _alteration_detected: bool = False
        _fraud_score: float = 0.0
        _shap_values: dict = {}
        _fraud_scored: bool = False   # True once score_fraud has run (normal step 6 or the exit-path backstop)
        _sig_match_score: float = 0.0
        _sig_verdict: str = "UNKNOWN"
        _pps_verdict: str = "NOT_CHECKED"
        _cbs_status: str = "NOT_CHECKED"
        # Step accumulator — append after each activity; finalise() builds InstrumentDigest
        _steps: list[StepResult] = []

        # OCR state — populated by ocr_extract, carried into persist_decision audit row
        _ocr_confidence: float = 0.0
        _ocr_engines_used: list = []
        _instrument_category: str = "CHEQUE"   # set after OCR; finalise() reads it on EVERY exit incl. pre-OCR ones
        _indic_ks_active: bool = False
        _micr_line: str = ""
        _ocr_cheque_date: Optional[_date_type] = None
        _ocr_amount_figures: Optional[float] = None
        _ocr_amount_words: Optional[str] = None
        _ocr_ifsc: Optional[str] = None

        # Step 1: Spawn IET watchdog FIRST — before any activity (non-negotiable)
        watchdog = await workflow.start_child_workflow(
            IETWatchdogWorkflow.run,
            IETWatchdogInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                iet_deadline=inp.iet_deadline,
                workflow_id=wf_id,
            ),
            id=self.iet_watchdog_id(inp.bank_id, inp.instrument_id),
            parent_close_policy=ParentClosePolicy.ABANDON,
        )
        self._watchdog_spawned = True

        # Step 2: Mark leaf as PRESENTED in the vault immediately.
        # DuplicatePresentmentError → STP_RETURN (no AI work for a known duplicate).
        # Any other vault error → logged and ignored (IET breach > vault miss).
        from modules.cts.workflows.activities.leaf_lifecycle import (
            MarkLeafPresentedInput, mark_leaf_presented,
        )
        from modules.cts.vaults.cheque_leaf_vault import DuplicatePresentmentError
        _leaf_duplicate = False
        try:
            await workflow.execute_activity(
                mark_leaf_presented,
                MarkLeafPresentedInput(
                    bank_id=inp.bank_id,
                    account_number=inp.account_number,
                    cheque_number=inp.cheque_number,
                    instrument_id=inp.instrument_id,
                ),
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=RetryPolicy(
                    maximum_attempts=2,
                    non_retryable_error_types=["DuplicatePresentmentError"],
                ),
            )
        except Exception as _leaf_exc:
            if _is_duplicate_presentment(_leaf_exc):
                # finalise() is defined further down; act on this right after it exists.
                _leaf_duplicate = True
            else:
                # Non-duplicate vault error — log and continue (never block IET)
                log.warning(
                    "cheque_workflow.mark_presented_failed",
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    error=str(_leaf_exc),
                )

        human_review_timeout = int(
            inp.cts_config.get("human_review_max_wait_minutes", 55)
        )

        def _get(obj, key):
            return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

        async def _classify(needs_human: bool, system_decision: Optional[str] = None) -> Optional[str]:
            """The review bucket for this cheque, or None. Best-effort: it never raises and never delays or changes a
            decision. Only runs when the bank has bucket routing on."""
            if not inp.cts_config.get("bucket_routing_enabled"):
                return None
            try:
                from modules.cts.workflows.activities.classify_bucket import ClassifyBucketInput
                res = await workflow.execute_activity(
                    "classify_bucket",
                    ClassifyBucketInput(
                        bank_id=inp.bank_id, instrument_id=inp.instrument_id, account_number=inp.account_number,
                        presented_amount=inp.presented_amount, needs_human=needs_human, system_decision=system_decision,
                        cfg={k: v for k, v in inp.cts_config.items() if k.startswith(("bucket_", "sip_"))},
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
                return _get(res, "bucket")
            except Exception as _cls_exc:
                if type(_cls_exc).__name__ == "CancelledError":
                    raise
                workflow.logger.warning(f"classify_bucket failed; continuing without a bucket: {type(_cls_exc).__name__}")
                return None

        async def _hold_for_sip(decision: str, rationale: str, context_extra: Optional[dict]) -> bool:
            """Hand a SYSTEM decision to a reviewer in a SIP bucket instead of filing it here. True if it was handed
            over (the review workflow then files either the reviewer's decision or, on timeout, the system's own).
            Never holds when routing is off, for sub-member cheques, when too close to the IET, when nobody connected
            to the bucket is logged in, or when anything fails: in all of those the decision is filed immediately."""
            cfg = inp.cts_config
            if not cfg.get("bucket_routing_enabled") or inp.smb_id:
                return False
            remaining_min = (inp.iet_deadline - workflow.now().timestamp()) / 60.0
            guard = float(cfg.get("sip_iet_guard_minutes", 10))
            if remaining_min <= guard:
                return False
            system_decision = "CONFIRM" if decision == "STP_CONFIRM" else "RETURN"
            bucket = await _classify(False, system_decision)
            if bucket not in ("SIP_SUCCESS", "SIP_REJECT"):
                return False
            try:
                from modules.cts.workflows.activities.classify_bucket import SipHoldInput
                check = await workflow.execute_activity(
                    "sip_hold_check",
                    SipHoldInput(bank_id=inp.bank_id, bucket=bucket,
                                 cfg={k: v for k, v in cfg.items() if k.startswith(("bucket_", "sip_"))}),
                    start_to_close_timeout=timedelta(seconds=10),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
                if not _get(check, "hold"):
                    return False
            except Exception as _hold_exc:
                if type(_hold_exc).__name__ == "CancelledError":
                    raise
                workflow.logger.warning(f"sip_hold_check failed; filing without a hold: {type(_hold_exc).__name__}")
                return False

            hold_minutes = max(1, int(round(min(float(cfg.get("sip_review_timeout_minutes", 15)), remaining_min - guard))))
            try:
                # If the IET watchdog ever has to fire, it must file the system's real decision, not a blind CONFIRM.
                await watchdog.signal(IETWatchdogWorkflow.decision_ready, system_decision)
            except Exception as exc:
                log.critical("cheque_workflow.watchdog_signal_failed", instrument_id=inp.instrument_id, error=str(exc))
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(
                    event_type="CTS_WF_HUMAN_REVIEW_QUEUED", bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                    payload={"rationale": rationale, "sip_hold": True, "bucket": bucket,
                             "system_decision": system_decision, "hold_minutes": hold_minutes, **(context_extra or {})},
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=_AUDIT_RETRY,
            )
            await workflow.start_child_workflow(
                HumanReviewWorkflow.run,
                HumanReviewInput(
                    instrument_id=inp.instrument_id, bank_id=inp.bank_id, workflow_id=wf_id,
                    context_bundle={"rationale": rationale, "sip_hold": True, **(context_extra or {})},
                    iet_deadline=inp.iet_deadline,
                    review_timeout_minutes=hold_minutes,
                    bucket=bucket, system_decision=system_decision,
                ),
                id=f"cts-humanreview-{inp.bank_id}-{inp.instrument_id}",
                task_queue=humanreview_task_queue_for_tier(inp.bank_id, inp.queue_tier),
                parent_close_policy=ParentClosePolicy.ABANDON,
                memo=_review_memo(inp, _instrument_category),
            )
            return True

        async def finalise(
            decision: str, rationale: str, shap_values: Optional[dict] = None,
            context_extra: Optional[dict] = None,
            review_timeout_minutes: int = human_review_timeout,
            stp_eligible: bool = False,
            ai_recommendation: Optional[str] = None,
            step_outcome: Optional[str] = None,   # outcome of the step that triggered finalise
            step_reason: Optional[str] = None,
        ) -> ChequeWorkflowResult:
            """Every exit point of this workflow routes through here — this is
            the ASTRA-02 fix: previously every branch just returned a result
            in-memory, so nothing was ever filed to NGCH or written to the
            audit trail (file_to_ngch / write_audit were imported but unused).

            STP_CONFIRM / STP_RETURN: file to NGCH directly, signalling the
            watchdog with the real decision first so a T-30s emergency-fire
            during a slow filing uses the true decision, not a blind CONFIRM.

            HUMAN_REVIEW: no valid NGCH decision exists yet. Push to the ops
            review queue and start HumanReviewWorkflow (ABANDON — it outlives
            this workflow, which returns immediately). HumanReviewWorkflow
            itself signals the watchdog once a reviewer decides or the 55-min
            window times out.
            """
            nonlocal _fraud_score, _shap_values, _fraud_scored
            # The watchdog already filed this instrument at T-30s (IET). Record what the pipeline would have
            # decided in the rationale, but never file or queue again - and say so in the result.
            if self._iet_emergency_decision:
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id, bank_id=inp.bank_id,
                    decision=self._iet_emergency_decision,
                    rationale=(get_message("CTS_IET_EMERGENCY_FILED_THE_IET", iet_emergency_decision=self._iet_emergency_decision, decision=decision, rationale=rationale)),
                    shap_values=shap_values or _shap_values or {},
                    emergency_iet_filed=True,
                )

            # Fraud scoring runs for EVERY instrument. Early exits (OCR quality, MICR number mismatch,
            # signature flags ...) leave before step 6, so score here — best-effort, never blocks or
            # alters the decision — with whatever evidence exists at that point.
            if not _fraud_scored:
                _fraud_scored = True
                try:
                    _fr = await workflow.execute_activity(
                        score_fraud,
                        FraudActivityInput(
                            instrument_id=inp.instrument_id,
                            bank_id=inp.bank_id,
                            amount=inp.presented_amount,
                            micr_line=_micr_line,
                            ocr_confidence=_ocr_confidence,
                            alteration_detected=_alteration_detected,
                            account_last4=inp.account_number[-4:],
                        ),
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=RetryPolicy(maximum_attempts=1),   # best-effort backstop: no retry delay on an exit path
                    )
                    _fraud_score = _fr.fraud_score
                    _shap_values = _fr.shap_values or {}
                except Exception as _fraud_exc:
                    workflow.logger.warning(f"exit-path fraud scoring failed; deciding without a score: {_fraud_exc!r}")

            # Persist to cts.agent_decisions (YugabyteDB) before Immudb audit write.
            # Best-effort: degrades gracefully if db_pool unavailable — never blocks workflow.
            from modules.cts.workflows.activities.persist_decision import (
                PersistDecisionInput, persist_agent_decision,
            )
            _decided_at = workflow.now().timestamp()
            _digest = build_digest(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                pipeline="INWARD",
                workflow_id=wf_id,
                started_at=_started_at,
                decided_at=_decided_at,
                final_decision=decision,
                accumulated_steps=list(_steps),
                shap_values=shap_values or _shap_values,
            )
            try:
                await workflow.execute_activity(
                    persist_agent_decision,
                    PersistDecisionInput(
                        instrument_id=inp.instrument_id,
                        bank_id=inp.bank_id,
                        workflow_id=wf_id,
                        decision=decision,
                        decision_reason=rationale,
                        fraud_score=_fraud_score,
                        shap_values=shap_values or _shap_values,
                        processing_started_at=_started_at,
                        processing_completed_at=_decided_at,
                        alteration_detected=_alteration_detected,
                        signature_match_score=_sig_match_score,
                        signature_verdict=_sig_verdict,
                        pps_verdict=_pps_verdict,
                        cbs_balance_status=_cbs_status,
                        ocr_engines_used=_ocr_engines_used,
                        indic_ocr_kill_switch_active=_indic_ks_active,
                        instrument_category=_instrument_category,
                        cheque_date=_ocr_cheque_date.isoformat() if _ocr_cheque_date else None,
                        iet_margin_seconds=0,
                        steps_digest=_digest.model_dump(),
                        registry_version=_digest.registry_version,
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=_AUDIT_RETRY,
                )
            except Exception as exc:
                log.warning(
                    "cheque_workflow.persist_decision_failed",
                    instrument_id=inp.instrument_id, bank_id=inp.bank_id, error=str(exc),
                )

            _sip_held = False
            if decision in ("STP_CONFIRM", "STP_RETURN"):
                _sip_held = await _hold_for_sip(decision, rationale, context_extra)
            if _sip_held:
                rationale = f"sip_hold: {rationale}"      # held for a SIP-bucket reviewer; the review workflow files it
            elif decision in ("STP_CONFIRM", "STP_RETURN"):
                ngch_decision = "CONFIRM" if decision == "STP_CONFIRM" else "RETURN"
                try:
                    await watchdog.signal(IETWatchdogWorkflow.decision_ready, ngch_decision)
                except Exception as exc:
                    # No self-healing path recovers from this: if the watchdog
                    # never learns the real decision, an emergency-fire at T-30s
                    # falls back to blind CONFIRM — exactly the ASTRA-02 bug.
                    log.critical(
                        "cheque_workflow.watchdog_signal_failed",
                        instrument_id=inp.instrument_id, error=str(exc),
                    )

                ack_id = None
                filed_by_watchdog = False
                try:
                    ngch_result = await workflow.execute_activity(
                        file_to_ngch,
                        NGCHFilerInput(
                            instrument_id=inp.instrument_id, bank_id=inp.bank_id,
                            workflow_id=wf_id, decision=ngch_decision,
                        ),
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=_NGCH_FILING_RETRY,
                    )
                    ack_id = ngch_result.acknowledgement_id
                except Exception as exc:
                    cause = getattr(exc, "cause", None)
                    if getattr(cause, "type", None) != "DuplicateFilingError":
                        # Genuine failure (NGCH unavailable, etc.) — not a safe
                        # race loss. The IET watchdog is still running and will
                        # emergency-file at T-30s; propagate so Temporal surfaces
                        # this workflow failure rather than silently losing it.
                        raise
                    # The watchdog won the race and already filed this decision.
                    log.warning(
                        "cheque_workflow.watchdog_won_filing_race",
                        instrument_id=inp.instrument_id, decision=ngch_decision,
                    )
                    filed_by_watchdog = True

                try:
                    await watchdog.signal(IETWatchdogWorkflow.filing_complete)
                except Exception as exc:
                    # Self-healing: worst case is one redundant NGCH attempt,
                    # which itself resolves via the same DuplicateFilingError path.
                    log.warning(
                        "cheque_workflow.watchdog_stand_down_signal_failed",
                        instrument_id=inp.instrument_id, error=str(exc),
                    )

                event_type = "CTS_NGCH_FILED_CONFIRM" if decision == "STP_CONFIRM" else "CTS_NGCH_FILED_RETURN"
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(
                        event_type=event_type, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id,
                        payload={
                            "rationale": rationale,
                            "acknowledgement_id": ack_id,
                            "filed_by_watchdog": filed_by_watchdog,
                            **(context_extra or {}),
                        },
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=_AUDIT_RETRY,
                )
            else:  # HUMAN_REVIEW
                # No valid NGCH decision exists yet. write_audit records that this
                # workflow routed to review; HumanReviewWorkflow itself owns the
                # push_to_review_queue call (its own Step 1) — calling it again
                # here would double-publish the same item to the ops Kafka topic.
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(
                        event_type="CTS_WF_HUMAN_REVIEW_QUEUED", bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id,
                        payload={"rationale": rationale, **(context_extra or {})},
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=_AUDIT_RETRY,
                )
                _hr_bucket = await _classify(True)
                await workflow.start_child_workflow(
                    HumanReviewWorkflow.run,
                    HumanReviewInput(
                        instrument_id=inp.instrument_id, bank_id=inp.bank_id,
                        workflow_id=wf_id,
                        context_bundle={"rationale": rationale, **(context_extra or {})},
                        iet_deadline=inp.iet_deadline,
                        review_timeout_minutes=review_timeout_minutes,
                        bucket=_hr_bucket,
                        # Maker-checker: the reviewer's decision goes to a second person before it is filed.
                        maker_checker=bool(inp.cts_config.get("maker_checker_enabled")),
                        checker_timeout_minutes=max(1, int(inp.cts_config.get("checker_review_timeout_minutes", 15))),
                        iet_guard_minutes=max(0, int(inp.cts_config.get("sip_iet_guard_minutes", 10))),
                    ),
                    id=f"cts-humanreview-{inp.bank_id}-{inp.instrument_id}",
                    task_queue=humanreview_task_queue_for_tier(inp.bank_id, inp.queue_tier),
                    parent_close_policy=ParentClosePolicy.ABANDON,
                    memo=_review_memo(inp, _instrument_category),
                )

            # SMB side effects — only for sub-member-tagged instruments on terminal STP decisions.
            # HUMAN_REVIEW is not terminal here; HumanReviewWorkflow emits its own ledger entry.
            if inp.smb_id and decision in ("STP_CONFIRM", "STP_RETURN"):
                session_date = workflow.now().strftime("%Y%m%d")
                clearing_session = inp.cts_config.get("clearing_session", "MORNING")
                bucket = "STP_PASS" if decision == "STP_CONFIRM" else "STP_RETURN"

                if decision == "STP_RETURN":
                    try:
                        await workflow.execute_activity(
                            notify_sub_member_return,
                            args=[
                                inp.instrument_id,
                                inp.bank_id,
                                inp.smb_id,
                                rationale,
                                bucket,
                                mask_amount(inp.presented_amount),
                                inp.instrument_id[-4:],
                            ],
                            start_to_close_timeout=timedelta(seconds=30),
                            retry_policy=_CBS_RETRY,
                        )
                    except Exception as exc:
                        log.warning(
                            "cheque_workflow.smb_notify_degraded",
                            instrument_id=inp.instrument_id,
                            bank_id=inp.bank_id,
                            smb_id=inp.smb_id,
                            error=str(exc),
                        )

                try:
                    await workflow.execute_activity(
                        emit_batch_ledger_update,
                        args=[inp.bank_id, inp.smb_id, session_date, clearing_session, bucket],
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=_CBS_RETRY,
                    )
                except Exception as exc:
                    log.warning(
                        "cheque_workflow.smb_ledger_update_degraded",
                        instrument_id=inp.instrument_id,
                        bank_id=inp.bank_id,
                        smb_id=inp.smb_id,
                        error=str(exc),
                    )

            # Fire-and-forget OCR feedback signal — never blocks return.
            # FeedbackAccumulatorWorkflow must be running (started at bank onboarding).
            # If it's not yet running, FeedbackEmitWorkflow logs a warning and exits;
            # the main cheque decision is unaffected.
            try:
                await workflow.start_child_workflow(
                    FeedbackEmitWorkflow.run,
                    FeedbackInput(
                        instrument_id=inp.instrument_id,
                        bank_id=inp.bank_id,
                        ocr_payee=inp.presented_payee,
                        name_match_score=0.0,  # placeholder — improves when payee score threaded through
                        workflow_decision=decision,
                        image_path=inp.image_url,
                        account_suffix=inp.account_number[-4:],
                        ngch_filed_ok=(decision != "HUMAN_REVIEW" and not _sip_held),
                    ),
                    id=f"cts-feedback-emit-{inp.bank_id}-{inp.instrument_id}",
                    parent_close_policy=ParentClosePolicy.ABANDON,
                )
            except Exception as exc:
                log.warning(
                    "cheque_workflow.feedback_emit_failed",
                    instrument_id=inp.instrument_id, bank_id=inp.bank_id, error=str(exc),
                )

            log.info(
                "cheque_workflow.complete",
                instrument_id=inp.instrument_id, bank_id=inp.bank_id, decision=decision,
            )
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id, bank_id=inp.bank_id,
                decision=decision, rationale=rationale, shap_values=shap_values or {},
                stp_eligible=stp_eligible,
                ai_recommendation=ai_recommendation,
            )

        if _leaf_duplicate:
            return await finalise(
                "STP_RETURN",
                get_message("CTS_DUPLICATE_PRESENTMENT_CHEQUE_LEAF_AL"),
            )

        # Drawee name for the reviewer, from the bank's own account record (never OCR).
        # Done before OCR so even an OCR-low-confidence review has the name. Best-effort: the activity degrades internally and a failure here must never alter the decision.
        try:
            await workflow.execute_activity(
                "record_drawee_name",
                DraweeNameInput(account_number=inp.account_number, bank_id=inp.bank_id, instrument_id=inp.instrument_id),
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except Exception:
            workflow.logger.warning("record_drawee_name failed; continuing without a CBS drawee name")

        # Step 1.4: image quality (RRC 39, "image not clear"). Deterministic and model-free, so it runs before
        # any OCR is spent on an unreadable image. FAIL -> a human decides whether to return it; an
        # UNAVAILABLE check (or one that cannot run) never blocks a cheque.
        try:
            from modules.cts.workflows.activities.image_quality import IQAInput
            _iqa = await workflow.execute_activity(
                "check_image_quality",
                IQAInput(image_url=inp.image_url, instrument_id=inp.instrument_id, bank_id=inp.bank_id),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
            _iqa_outcome = _iqa.get("outcome") if isinstance(_iqa, dict) else getattr(_iqa, "outcome", None)
            _iqa_reason = _iqa.get("reason") if isinstance(_iqa, dict) else getattr(_iqa, "reason", None)
        except Exception:
            _iqa_outcome, _iqa_reason = None, None
            workflow.logger.warning("check_image_quality could not run; continuing")
        if _iqa_outcome == "FAIL":
            return await finalise(
                "HUMAN_REVIEW", f"image_quality_fail: {_iqa_reason} (RRC 39 candidate: image not clear)",
            )

        # Step 1.5: ocr_extract — GOT-OCR2.0 (Latin) + IndicOCR (Devanagari/regional scripts)
        # Extracts: date, amount_figures, amount_words, payee, IFSC, MICR from image.
        # Runs BEFORE Vision LLM so stale/post-dated/IFSC-mismatch early-exits save
        # the 120-second Qwen2-VL call. Low-confidence → HUMAN_REVIEW immediately.
        from modules.cts.workflows.activities.ocr import ocr_extract, OCRActivityInput

        # The OCR step now includes independent second reads (payee, MICR, amount) over cloud/GPU models, so its
        # budget is config-driven. If it still fails or times out it must DEGRADE to human review: letting the
        # workflow fail files nothing and, near the IET deadline, the watchdog would deem the item approved.
        try:
            ocr_result = await workflow.execute_activity(
                ocr_extract,
                OCRActivityInput(
                    image_url=inp.image_url,
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                ),
                start_to_close_timeout=timedelta(seconds=int(inp.cts_config.get("ocr_activity_timeout_seconds", 120))),
                retry_policy=_AI_ACTIVITY_RETRY,
            )
        except Exception as _ocr_exc:
            if type(_ocr_exc).__name__ == "CancelledError":
                raise
            workflow.logger.warning(f"ocr_extract failed; routing to human review: {type(_ocr_exc).__name__}")
            return await finalise("HUMAN_REVIEW", f"ocr_activity_failed: {type(_ocr_exc).__name__}")

        _ocr_confidence = ocr_result.overall_confidence
        _ocr_engines_used = ocr_result.ocr_engines_used
        _indic_ks_active = ocr_result.indic_ocr_kill_switch_active
        _instrument_category = ocr_result.instrument_category
        _micr_line = ocr_result.micr_line or ""
        _ocr_cheque_date = _recorded_cheque_date(ocr_result)
        _ocr_amount_figures = _parse_amount_figures(ocr_result.amount_figures)
        _ocr_amount_words = ocr_result.amount_words
        _ocr_ifsc = ocr_result.ifsc_code

        _steps.append(StepResult(
            step_id="ocr_extract",
            outcome="FAIL" if ocr_result.outcome == "HUMAN_REVIEW" else "PASS",
            reason=ocr_result.low_confidence_reason or None,
            score=_ocr_confidence,
            extra={"engines": _ocr_engines_used, "indic_ks": _indic_ks_active},
        ))

        # A suspended sub-member bank's cheque is never confirmed or returned by the system: the sponsor's reviewers
        # decide it. If the check itself fails the cheque carries on, so a database blip cannot stop clearing.
        if workflow.patched("sub-member-suspension"):
            try:
                _smb = await workflow.execute_activity(
                    "check_sub_member_suspension",
                    {"bank_id": inp.bank_id, "instrument_id": inp.instrument_id,
                     "sort_code": ocr_result.bank_branch_code or "",
                     "ifsc": inp.ngch_ifsc or ocr_result.ifsc_code or ""},
                    start_to_close_timeout=timedelta(seconds=10),
                    retry_policy=RetryPolicy(maximum_attempts=2),
                )
            except Exception as _smb_exc:
                if type(_smb_exc).__name__ == "CancelledError":
                    raise
                workflow.logger.warning(f"check_sub_member_suspension failed; continuing: {type(_smb_exc).__name__}")
                _smb = None
            if _smb and _smb.get("suspended"):
                return await finalise("HUMAN_REVIEW", f"sub_member_suspended: {_smb.get('sub_member_id')}")

        # Cross-check the MICR-read cheque number against the NGCH presentment metadata. A digit
        # misread inside the sort-code window can't be caught by bank-code anchoring; a number that
        # disagrees with the presented one is never trusted — a human looks at it.
        _presented_no = (inp.cheque_number or "").strip()
        _ocr_no = (ocr_result.cheque_number or "").strip()
        if _presented_no.isdigit() and _ocr_no.isdigit() and _presented_no.lstrip("0") != _ocr_no.lstrip("0"):
            return await finalise(
                "HUMAN_REVIEW", f"micr_cheque_number_mismatch: presented {_presented_no}, read {_ocr_no}",
            )

        # Amount cross-check against the presentment data: a figure that is self-consistent with its own
        # words but disagrees with the NGCH amount (Lot 2: Rs 2,00,000 read as 9,00,000 in both) is
        # exactly what the figures-vs-words check cannot see.
        _read_amt = _parse_amount_figures(ocr_result.amount_figures)
        if inp.presented_amount and _read_amt is not None:
            _tol = float(inp.cts_config.get("amount_presented_tolerance", 1.0))
            if abs(_read_amt - inp.presented_amount) > _tol:
                return await finalise(
                    "HUMAN_REVIEW",
                    f"amount_presented_mismatch: read {_read_amt:.2f}, presented {inp.presented_amount:.2f}",
                )

        # Branch-master check: a sort code that is not one of this bank's real branches is never trusted
        # (a digit misread inside the sort-code window cannot be caught by bank-code anchoring).
        # cts.micr_branch_master empty = check disabled.
        _master = inp.cts_config.get("micr_branch_master") or []
        if _master:
            _code = (ocr_result.bank_branch_code or "").strip()
            if not _code:
                return await finalise("HUMAN_REVIEW", "micr_sort_code_unreadable")
            if _code not in {str(c).strip() for c in _master}:
                return await finalise("HUMAN_REVIEW", f"micr_sort_code_not_in_branch_master: {_code}")

        # Reference-payee cross-check: when presentment / PPS data carries the payee, the handwritten
        # name read from the image must match it letter-for-letter (format ignored). A one-letter
        # difference is exactly the confident-wrong read a single OCR pass cannot see.
        from modules.cts.workflows.activities.ocr import _payee_names_agree
        _ref_payee = (inp.presented_payee or "").strip()
        _ref_letters = "".join(ch for ch in _ref_payee if ch.isalnum())
        if (
            ocr_result.payee and "payee" not in ocr_result.low_confidence_fields
            and len(_ref_letters) >= 3 and _ref_payee.upper() != "UNKNOWN"
        ):
            _min_sim = float(inp.cts_config.get("payee_reference_min_similarity", 0.97))
            if not _payee_names_agree(ocr_result.payee, _ref_payee, _min_sim):
                return await finalise(
                    "HUMAN_REVIEW",
                    f"payee_presented_mismatch: read '{ocr_result.payee}', presented '{_ref_payee}'",
                )

        if ocr_result.outcome == "HUMAN_REVIEW":
            # Multisignal rescue: don't hard-exit yet if the ONLY weak fields are
            # payee/amount_words (never feed a hard auto-return gate — see
            # _MULTISIGNAL_RESCUE_FIELDS) and there's a real account number to
            # actually run CBS/signature/fraud corroboration with. Falls through
            # to the normal pipeline below; synthesise_decision's existing
            # ocr_confidence soft gate + combined_confidence formula makes the real
            # call using ALL signals, not just this one. Any other low-confidence
            # cause (date, amount_figures, amount mismatch, MODEL_UNAVAILABLE, no
            # account number) still exits immediately exactly as before.
            #
            # Corrected 2026-09-24: this used to require a MICR-derived
            # ocr_result.account_number_last4, which real Indian CTS-2010 MICR
            # bands can never produce (6+9+2=17 digit cheque-no/sort-code/
            # transaction-code layout — no account number field exists in MICR
            # at all; modules/cts/scanner/micr.py wrongly assumed a 23-digit
            # layout with a 6-digit account segment since it was first written,
            # so this condition was unsatisfiable on every real cheque). The
            # account number this gate actually needs is the one already known
            # from presentment metadata — inp.account_number — independent of
            # OCR/MICR quality, and the same value CBS/signature lookups below
            # already key off.
            _rescue_enabled = bool(inp.cts_config.get("ocr_multisignal_rescue_enabled", False))   # default OFF: unreadable payee/words -> human review
            _rescuable = (
                _rescue_enabled
                and bool(ocr_result.low_confidence_fields)
                and set(ocr_result.low_confidence_fields) <= _MULTISIGNAL_RESCUE_FIELDS
                and not ocr_result.amount_mismatch
                and ocr_result.payee_reread_status != "DISAGREE"   # two reads disagree on the name: never rescue
                and not ocr_result.degraded
                and bool(inp.account_number)
            )
            if not _rescuable:
                return await finalise(
                    "HUMAN_REVIEW",
                    f"ocr_quality_{ocr_result.low_confidence_reason or 'low_confidence'}",
                    context_extra={
                        "ocr_engines_used": _ocr_engines_used,
                        "indic_ks_active": _indic_ks_active,
                        "degraded": ocr_result.degraded,
                    },
                )
            log.info(
                "ocr.multisignal_rescue_attempted",
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                low_confidence_fields=ocr_result.low_confidence_fields,
                ocr_confidence=_ocr_confidence,
            )
            _steps.append(StepResult(
                step_id="ocr_multisignal_rescue",
                outcome="PASS",
                reason=get_message("CTS_WEAK_FIELDS_DEFERRED_TO_SYNTHESISE", low_confidence_fields=ocr_result.low_confidence_fields),
                score=_ocr_confidence,
            ))

        # Step 2: detect_alteration — Vision LLM FIRST on drawee side
        # Kill-switch checkpoint 1: resolved fresh right before the Vision LLM
        # call so detect_alteration can skip Qwen2-VL entirely under KC.
        kc1_lookup = await workflow.execute_activity(
            get_kill_switch_status,
            KillSwitchLookupInput(bank_id=inp.bank_id, smb_id=inp.smb_id),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )
        _steps.append(StepResult(
            step_id="kill_switch_1",
            outcome="PASS",
            extra={"mode": kc1_lookup.get("mode") if isinstance(kc1_lookup, dict) else getattr(kc1_lookup, "mode", "NONE")},
        ))

        alteration_result = await workflow.execute_activity(
            detect_alteration,
            args=[
                AlterationActivityInput(
                    image_url=inp.image_url,
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    cheque_amount=inp.presented_amount,
                    smb_id=inp.smb_id,
                ),
                kc1_lookup,
            ],
            start_to_close_timeout=timedelta(seconds=120),
            retry_policy=_AI_ACTIVITY_RETRY,
        )
        _alteration_detected = alteration_result.alteration_detected
        _steps.append(StepResult(
            step_id="alteration_detect",
            outcome="FAIL" if alteration_result.alteration_detected else "PASS",
            score=getattr(alteration_result, "tamper_risk_score", None),
        ))
        if alteration_result.alteration_detected:
            return await finalise("HUMAN_REVIEW", "alteration_detected")

        # Step 2.5: check_security_features — CTS-2010 mandatory security print
        # DEGRADED on any AI/scanner failure → never blocks clearing; log and continue.
        from modules.cts.workflows.activities.security_features import (
            SecurityFeaturesInput, check_security_features,
        )
        sec_result = await workflow.execute_activity(
            check_security_features,
            SecurityFeaturesInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                image_url=inp.image_url,
                smb_id=inp.smb_id,
            ),
            start_to_close_timeout=timedelta(seconds=90),
            retry_policy=_AI_ACTIVITY_RETRY,
        )
        _steps.append(StepResult(
            step_id="security_features",
            outcome="FAIL" if sec_result.outcome == "HUMAN_REVIEW" else (
                "DEGRADED" if sec_result.outcome == "DEGRADED" else "PASS"
            ),
            reason=None if sec_result.outcome not in ("HUMAN_REVIEW", "DEGRADED") else sec_result.outcome,
            extra={"missing": getattr(sec_result, "missing_features", [])},
        ))
        if sec_result.outcome == "HUMAN_REVIEW":
            return await finalise(
                "HUMAN_REVIEW",
                f"security_features_missing: {sec_result.missing_features}",
            )
        # DEGRADED → proceed (AI unavailable is not a reason to block clearing)

        # Step 3: check_stop_payment — Bloom pre-check + CBS confirm
        stop_result = await workflow.execute_activity(
            check_stop_payment,
            StopPaymentActivityInput(
                account_number=inp.account_number,
                cheque_number=inp.cheque_number,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )
        _steps.append(StepResult(
            step_id="stop_payment",
            outcome="FAIL" if stop_result.outcome in ("STP_RETURN", "HUMAN_REVIEW") else "PASS",
            reason=stop_result.stop_reason or None,
        ))
        if stop_result.outcome == "STP_RETURN":
            return await finalise(
                "STP_RETURN", get_message("CTS_STOP_PAYMENT", stop_reason=stop_result.stop_reason),
            )
        if stop_result.outcome == "HUMAN_REVIEW":
            return await finalise(
                "HUMAN_REVIEW",
                get_message("CTS_STOP_PAYMENT_CHECK_2", value=stop_result.stop_reason or 'bloom_hit'),
            )

        # Step 3a: validate_ifsc — confirm presentment IFSC belongs to this bank / SMB
        from modules.cts.workflows.activities.ifsc_validator import (
            IFSCValidatorInput, validate_ifsc,
        )
        if inp.ngch_ifsc:
            ifsc_result = await workflow.execute_activity(
                validate_ifsc,
                IFSCValidatorInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    ifsc_to_validate=inp.ngch_ifsc,
                    smb_id=inp.smb_id,
                ),
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=_CBS_RETRY,
            )
            _steps.append(StepResult(
                step_id="ifsc_validate",
                outcome="FAIL" if ifsc_result.outcome == "HUMAN_REVIEW" else "PASS",
                reason=ifsc_result.reason or None,
            ))
            if ifsc_result.outcome == "HUMAN_REVIEW":
                return await finalise(
                    "HUMAN_REVIEW",
                    get_message("CTS_IFSC_REGISTRY", value=ifsc_result.reason or 'IFSC_NOT_IN_REGISTRY'),
                )

        # Step 4: lookup_pps
        pps_result = await workflow.execute_activity(
            lookup_pps,
            PPSActivityInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                account_number=inp.account_number,
                cheque_number=inp.cheque_number,
                presented_amount=inp.presented_amount,
                presented_payee=inp.presented_payee,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )

        _pps_verdict = pps_result.outcome
        _steps.append(StepResult(
            step_id="pps_lookup",
            outcome="PASS" if pps_result.outcome == "FOUND" else "FAIL",
            reason=pps_result.outcome if pps_result.outcome != "FOUND" else None,
        ))

        # Step 4.5: detect_signatures — count ink signatures, check fraud patterns
        from modules.cts.workflows.activities.detect_signatures import (
            detect_signatures, DetectSignaturesInput,
        )
        sig_detect = await workflow.execute_activity(
            detect_signatures,
            DetectSignaturesInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                image_url=inp.image_url,
            ),
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=_AI_ACTIVITY_RETRY,
        )

        _sig_detect_outcome = (
            "FAIL" if sig_detect.outcome in ("ABSENT", "DEGRADED") or sig_detect.fraud_flags
            else "PASS"
        )
        _steps.append(StepResult(
            step_id="sig_detect",
            outcome="DEGRADED" if sig_detect.outcome == "DEGRADED" else _sig_detect_outcome,
            reason=sig_detect.outcome if sig_detect.outcome != "PRESENT" else None,
            extra={"fraud_flags": list(sig_detect.fraud_flags) if sig_detect.fraud_flags else [],
                   "sig_count": sig_detect.sig_count},
        ))

        if sig_detect.outcome == "ABSENT":
            if _instrument_category == "DEMAND_DRAFT":
                # DD signature blocks sit under bank stamps and officer name blocks, where
                # detection is unreliable — a miss must go to a human, never an auto-return.
                return await finalise("HUMAN_REVIEW", "dd_signature_not_detected")
            # One detector miss must never return a cheque (Lot 2: a visible signature in Gujarati script
            # was reported absent). Default is a human check; a bank may opt in to the auto-return.
            if inp.cts_config.get("signature_absent_action", "HUMAN_REVIEW") == "AUTO_RETURN":
                return await finalise("STP_RETURN", "no_signature_on_cheque")
            return await finalise("HUMAN_REVIEW", "signature_not_detected")

        if sig_detect.outcome == "DEGRADED":
            return await finalise("HUMAN_REVIEW", "signature_detection_degraded")

        if sig_detect.fraud_flags:
            flags_str = ",".join(sig_detect.fraud_flags)
            return await finalise("HUMAN_REVIEW", f"signature_fraud_suspected:{flags_str}")

        # Step 5: verify_signature — handles 1 or N detected ink sigs uniformly.
        # Embeds each bbox, matches against all account signatories and their
        # specimens, applies mandate BRE (ANY_ONE / ALL_REQUIRED / QUORUM_N).
        sig_result = await workflow.execute_activity(
            verify_signature,
            SignatureActivityInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                account_number=inp.account_number,
                signature_image_url=inp.image_url,
                sig_count=sig_detect.sig_count,
                sig_bboxes=sig_detect.sig_bboxes,
                smb_id=inp.smb_id,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=_AI_ACTIVITY_RETRY,
        )

        _sig_match_score = sig_result.match_score or 0.0
        _sig_verdict = getattr(sig_result, "verdict", "UNKNOWN") or "UNKNOWN"
        _steps.append(StepResult(
            step_id="sig_verify",
            outcome="FAIL" if getattr(sig_result, "outcome", None) == "HUMAN_REVIEW" else "PASS",
            reason=getattr(sig_result, "miss_reason", None),
            score=_sig_match_score,
        ))

        # Vault miss / signature degraded: route immediately with explicit context
        # so the HRQ screen shows the true reason, not a generic sig_mismatch.
        if getattr(sig_result, "outcome", None) == "HUMAN_REVIEW":
            miss_reason = getattr(sig_result, "miss_reason", None) or "SIG_VERIFICATION_FAILED"
            cbs_tried = getattr(sig_result, "cbs_fallback_used", False)
            context_extra: dict = {"sig_miss_reason": miss_reason, "cbs_fallback_tried": cbs_tried}
            if miss_reason == "NO_SIGNATURE_IN_VAULT":
                context_extra["vault_miss"] = True
                context_extra["account_last4"] = inp.account_number[-4:]
            return await finalise(
                "HUMAN_REVIEW",
                f"signature_vault_miss_{miss_reason}",
                context_extra=context_extra,
            )

        # Step 6: score_fraud
        fraud_result = await workflow.execute_activity(
            score_fraud,
            FraudActivityInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                amount=inp.presented_amount,
                micr_line=_micr_line,          # from OCR — cross-check against NGCH metadata
                ocr_confidence=_ocr_confidence,  # from OCR — real confidence, not sig score proxy
                alteration_detected=alteration_result.alteration_detected,
                account_last4=inp.account_number[-4:],
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=_AI_ACTIVITY_RETRY,
        )

        _fraud_score = fraud_result.fraud_score
        _shap_values = fraud_result.shap_values or {}
        _fraud_scored = True
        _steps.append(StepResult(
            step_id="fraud_score",
            outcome="PASS",   # routing decision made by synthesise_decision, not here
            score=_fraud_score,
            extra={"shap_keys": list(_shap_values.keys())},
        ))

        # Stage D — Step 7.0: validate_cheque_series (vault mode default → Redis < 5ms; CBS mode → live call)
        from modules.cts.workflows.activities.cheque_series import (
            ChequeSeriesActivityInput, validate_cheque_series,
        )
        cheque_series_result = await workflow.execute_activity(
            validate_cheque_series,
            ChequeSeriesActivityInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                account_number=inp.account_number,
                cheque_number=inp.cheque_number,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )
        _steps.append(StepResult(
            step_id="cheque_series",
            outcome="FAIL" if cheque_series_result.outcome in ("STP_RETURN", "HUMAN_REVIEW") else "PASS",
            reason=cheque_series_result.reason or None,
        ))
        if cheque_series_result.outcome == "STP_RETURN":
            return await finalise(
                "STP_RETURN",
                get_message("CTS_CHEQUE_SERIES", reason=cheque_series_result.reason, return_reason_code=cheque_series_result.return_reason_code),
            )
        if cheque_series_result.outcome == "HUMAN_REVIEW":
            return await finalise(
                "HUMAN_REVIEW",
                get_message("CTS_CHEQUE_SERIES_2", value=cheque_series_result.reason or 'CBS_UNAVAILABLE'),
            )

        # Stage D — Step 7: check_cbs_balance
        cbs_balance_result = await workflow.execute_activity(
            check_cbs_balance,
            CBSActivityInput(
                account_number=inp.account_number,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )
        _cbs_status = cbs_balance_result.outcome
        _steps.append(StepResult(
            step_id="cbs_balance",
            outcome="FAIL" if cbs_balance_result.outcome in ("RETURN", "CBS_UNAVAILABLE") else "PASS",
            reason=cbs_balance_result.outcome if cbs_balance_result.outcome != "PROCEED" else None,
        ))
        if cbs_balance_result.outcome == "CBS_UNAVAILABLE":
            return await finalise("HUMAN_REVIEW", "cbs_unavailable_image_only_path")
        if cbs_balance_result.outcome == "RETURN":
            return await finalise(
                "STP_RETURN", get_message("CTS_CBS_BALANCE_CHECK_2", outcome=cbs_balance_result.outcome),
            )

        # Step 8: check_account_status
        acct_status_result = await workflow.execute_activity(
            check_account_status,
            CBSActivityInput(
                account_number=inp.account_number,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )
        _steps.append(StepResult(
            step_id="account_status",
            outcome="FAIL" if acct_status_result.outcome in ("RETURN", "HUMAN_REVIEW") else "PASS",
            reason=acct_status_result.account_status if acct_status_result.outcome != "PROCEED" else None,
        ))
        if acct_status_result.outcome == "RETURN":
            return await finalise(
                "STP_RETURN", get_message("CTS_ACCOUNT_STATUS", account_status=acct_status_result.account_status),
            )
        if acct_status_result.outcome == "HUMAN_REVIEW":
            return await finalise(
                "HUMAN_REVIEW",
                get_message("CTS_ACCOUNT_STATUS_REVIEW", account_status=acct_status_result.account_status),
            )

        # Kill-switch checkpoint 2: re-resolved independently of checkpoint 1 —
        # this is the backstop that catches an activation during the ~120s
        # Vision LLM call, which checkpoint 1 (before that call started) cannot see.
        kc2_lookup = await workflow.execute_activity(
            get_kill_switch_status,
            KillSwitchLookupInput(bank_id=inp.bank_id, smb_id=inp.smb_id),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_CBS_RETRY,
        )

        _steps.append(StepResult(
            step_id="kill_switch_2",
            outcome="PASS",
            extra={"mode": kc2_lookup.get("mode") if isinstance(kc2_lookup, dict) else getattr(kc2_lookup, "mode", "NONE")},
        ))

        # Step 9: synthesise_decision
        decision_result = await workflow.execute_activity(
            synthesise_decision,
            args=[
                DecisionInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    smb_id=inp.smb_id,
                    fraud_score=fraud_result.fraud_score,
                    ocr_confidence=_ocr_confidence,
                    signature_match_score=sig_result.match_score or 0.0,
                    signature_verifier_trained=bool(getattr(sig_result, "verifier_trained", False)),
                    cbs_outcome=cbs_balance_result.outcome,
                    alteration_detected=alteration_result.alteration_detected,
                    pps_outcome=pps_result.outcome,
                    available_balance=cbs_balance_result.available_balance,
                    cheque_amount=inp.presented_amount,
                    shap_values=fraud_result.shap_values,
                    kill_switch_mode=alteration_result.kill_switch_mode,
                    kill_switch_scope=alteration_result.kill_switch_scope,
                    # Presentment metadata carries no payee on the inward batch path (presented_payee=""): use the name the OCR read.
                    # Blank only when both are blank, which is the open-bearer case the gate exists for.
                    payee_name=(inp.presented_payee or "").strip() or (ocr_result.payee or ""),
                    ngch_ifsc=inp.ngch_ifsc,
                    ocr_ifsc=_ocr_ifsc,
                    cheque_date=_ocr_cheque_date.isoformat() if _ocr_cheque_date else None,
                    amount_figures=_ocr_amount_figures,
                    amount_words=_ocr_amount_words,
                ),
                inp.cts_config,
                kc2_lookup,  # KillSwitchLookupResult (Pydantic) — worker wrapper converts to KillSwitchStatus
            ],
            start_to_close_timeout=timedelta(seconds=15),
            retry_policy=_CBS_RETRY,
        )

        _steps.append(StepResult(
            step_id="synthesise_decision",
            outcome="PASS",
            reason=decision_result.rationale,
            extra={"decision": decision_result.decision,
                   "return_reason_code": getattr(decision_result, "return_reason_code", None)},
        ))

        # STP mode routing — applied only when AI decided STP_CONFIRM.
        # STP_RETURN and HUMAN_REVIEW are never changed by stp_mode.
        # Config keys: stp_mode (required), stp_supervised_confirm_threshold (for SELECTIVE).
        # Default to FULL_MANUAL (conservative) when stp_mode is absent.
        if decision_result.decision == "STP_CONFIRM":
            stp_mode = inp.cts_config.get("stp_mode", "FULL_MANUAL")
            supervised_threshold = inp.cts_config.get("stp_supervised_confirm_threshold", 0.95)
            supervised_timeout = int(inp.cts_config.get("stp_supervised_review_timeout_minutes", 30))

            if stp_mode == "FULL_STP":
                _steps.append(StepResult(step_id="stp_mode_routing", outcome="PASS",
                                         extra={"stp_mode": "FULL_STP"}))

            elif stp_mode == "SELECTIVE":
                if decision_result.stp_confidence >= supervised_threshold:
                    pass  # high confidence — auto-file
                else:
                    return await finalise(
                        "HUMAN_REVIEW",
                        f"stp_selective_threshold_not_met (confidence={decision_result.stp_confidence:.3f})",
                        decision_result.shap_values,
                        context_extra={"stp_eligible": True, "ai_recommendation": "CONFIRM",
                                       "stp_confidence": decision_result.stp_confidence},
                        stp_eligible=True,
                        ai_recommendation="CONFIRM",
                    )

            elif stp_mode == "SUPERVISED":
                return await finalise(
                    "HUMAN_REVIEW",
                    "stp_supervised_mode",
                    decision_result.shap_values,
                    context_extra={"stp_eligible": True, "stp_mode": "SUPERVISED",
                                   "ai_recommendation": "CONFIRM",
                                   "stp_confidence": decision_result.stp_confidence},
                    review_timeout_minutes=supervised_timeout,
                    stp_eligible=True,
                    ai_recommendation="CONFIRM",
                )

            else:  # FULL_MANUAL (or unknown mode — default conservative)
                return await finalise(
                    "HUMAN_REVIEW",
                    "stp_mode_full_manual",
                    decision_result.shap_values,
                    context_extra={"stp_eligible": True, "ai_recommendation": "CONFIRM"},
                    stp_eligible=True,
                    ai_recommendation="CONFIRM",
                )

        return await finalise(
            decision_result.decision, decision_result.rationale, decision_result.shap_values,
        )

    async def run_with_mocks(
        self,
        inp: ChequeWorkflowInput,
        mock_results: dict,
        on_watchdog_spawn: Optional[Callable] = None,
    ) -> ChequeWorkflowResult:
        """
        Testable orchestration method: accepts pre-built activity results.
        Production Temporal @workflow.run method wraps this logic.

        mock_results keys:
          ocr (optional — PROCEED assumed when absent for backward compatibility),
          alteration, compliance, stop_payment, pps, signature,
          fraud, cbs, account_status, decision, audit
        """
        # Step 1: Spawn IET watchdog FIRST — before any activity (non-negotiable)
        self._watchdog_spawned = False
        if on_watchdog_spawn:
            await on_watchdog_spawn(
                watchdog_id=self.iet_watchdog_id(inp.bank_id, inp.instrument_id),
                iet_deadline=inp.iet_deadline,
            )
        self._watchdog_spawned = True

        # Step 1.5: ocr_extract — GOT-OCR2.0 + IndicOCR
        # Optional in mock_results for backward compat; absent = treated as PROCEED.
        _ocr_mock = mock_results.get("ocr")
        if _ocr_mock is not None:
            _ocr_outcome = getattr(_ocr_mock, "outcome", "PROCEED")
            if _ocr_outcome == "HUMAN_REVIEW":
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    decision="HUMAN_REVIEW",
                    rationale=f"ocr_quality_{getattr(_ocr_mock, 'low_confidence_reason', None) or 'low_confidence'}",
                    shap_values={},
                )

        # Step 2: detect_alteration — Vision LLM FIRST on drawee side
        # Tampered cheque exits immediately — saves all downstream CBS/PPS/signature calls.
        alteration_result = mock_results["alteration"]
        if alteration_result.alteration_detected:
            log.info(
                "cheque_workflow.tampered_early_exit",
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                tamper_risk=getattr(alteration_result, "tamper_risk_score", 0.0),
            )
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale="alteration_detected",
                shap_values={},
            )

        # Step 2.5: check_security_features (optional — DEGRADED = proceed)
        _sec_mock = mock_results.get("security_features")
        if _sec_mock is not None and getattr(_sec_mock, "outcome", "PROCEED") == "HUMAN_REVIEW":
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale=f"security_features_missing: {getattr(_sec_mock, 'missing_features', [])}",
                shap_values={},
            )

        # Step 3: validate_cts2010 — image quality check on received inward image
        compliance_result = mock_results["compliance"]
        if not compliance_result.is_compliant:
            log.info(
                "cheque_workflow.cts2010_non_compliant",
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                violations=compliance_result.violations,
            )
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale=f"cts2010_violation: {compliance_result.violations}",
                shap_values={},
            )

        # Step 4: Bloom filter / stop-payment pre-check
        # Bloom hit → HUMAN_REVIEW (probabilistic — may be false positive, never auto-return).
        stop_payment_result = mock_results["stop_payment"]
        if stop_payment_result.outcome == "STP_RETURN":
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="STP_RETURN",
                rationale=get_message("CTS_STOP_PAYMENT", stop_reason=stop_payment_result.stop_reason),
                shap_values={},
            )
        if stop_payment_result.outcome == "HUMAN_REVIEW":
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale=get_message("CTS_STOP_PAYMENT_CHECK_2", value=stop_payment_result.stop_reason or 'bloom_hit_or_cbs_unavailable'),
                shap_values={},
            )

        # Step 4a: IFSC registry validation
        ifsc_result = mock_results.get("ifsc")
        if ifsc_result is not None and ifsc_result.outcome == "HUMAN_REVIEW":
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale=get_message("CTS_IFSC_REGISTRY", value=ifsc_result.reason or 'IFSC_NOT_IN_REGISTRY'),
                shap_values={},
            )

        # Step 5: PPS lookup
        pps_result = mock_results["pps"]

        # Step 5.5: Signature verification — single or multi-sig path.
        sig_count = mock_results.get("sig_count", 1)
        if sig_count == 0:
            # No signature on cheque — hard STP_RETURN (mirrors run() ABSENT path)
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="STP_RETURN",
                rationale="no_signature_on_cheque",
                shap_values={},
            )
        elif sig_count >= 2:
            # Multi-sig: MSVValidationWorkflow result drives routing.
            msv_r = mock_results.get("msv")
            if msv_r is None or msv_r.outcome != "GREEN":
                reason = "msv_not_configured" if msv_r is None else f"msv_{msv_r.outcome.lower()}"
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    decision="HUMAN_REVIEW",
                    rationale=reason,
                    shap_values={},
                )
            # GREEN: proceed — sig_result not needed downstream in run_with_mocks
        else:
            sig_result = mock_results["signature"]  # noqa: F841 — read for parity with run()

        # Step 7: Fraud scoring (always includes SHAP)
        fraud_result = mock_results["fraud"]

        # Stage D — Step 7.0: Cheque series validity (vault default → Redis; CBS mode → live call)
        cheque_series_result = mock_results.get("cheque_series")
        if cheque_series_result is not None:
            if cheque_series_result.outcome == "STP_RETURN":
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    decision="STP_RETURN",
                    rationale=get_message("CTS_CHEQUE_SERIES", reason=cheque_series_result.reason, return_reason_code=cheque_series_result.return_reason_code),
                    shap_values={},
                )
            if cheque_series_result.outcome == "HUMAN_REVIEW":
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    decision="HUMAN_REVIEW",
                    rationale=get_message("CTS_CHEQUE_SERIES_2", value=cheque_series_result.reason or 'CBS_UNAVAILABLE'),
                    shap_values={},
                )

        # Stage D — Step 8: CBS balance check — degrade gracefully on CBS unavailability
        cbs_result = mock_results["cbs"]
        if cbs_result.outcome == "CBS_UNAVAILABLE":
            log.warning(
                "cheque_workflow.cbs_unavailable_degrade",
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
            )
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale="cbs_unavailable_image_only_path",
                shap_values={},
            )
        if cbs_result.outcome in ("RETURN",):
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="STP_RETURN",
                rationale=get_message("CTS_CBS_BALANCE_CHECK_2", outcome=cbs_result.outcome),
                shap_values={},
            )

        # Step 9: Account status check (FROZEN/CLOSED/NPA → RETURN, DORMANT → HUMAN_REVIEW)
        account_status_result = mock_results["account_status"]
        if account_status_result.outcome == "RETURN":
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="STP_RETURN",
                rationale=get_message("CTS_ACCOUNT_STATUS", account_status=account_status_result.account_status),
                shap_values={},
            )
        if account_status_result.outcome == "HUMAN_REVIEW":
            return ChequeWorkflowResult(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                decision="HUMAN_REVIEW",
                rationale=get_message("CTS_ACCOUNT_STATUS_REVIEW", account_status=account_status_result.account_status),
                shap_values={},
            )

        # Step 10: Synthesise decision
        decision_result = mock_results["decision"]

        # STP mode routing — mirrors the same logic in run().
        # Applied only to STP_CONFIRM; STP_RETURN and HUMAN_REVIEW are untouched.
        if decision_result.decision == "STP_CONFIRM":
            stp_mode = inp.cts_config.get("stp_mode", "FULL_MANUAL")
            supervised_threshold = inp.cts_config.get("stp_supervised_confirm_threshold", 0.95)

            if stp_mode == "FULL_STP":
                pass  # auto-file — fall through

            elif stp_mode == "SELECTIVE":
                stp_conf = getattr(decision_result, "stp_confidence", 0.0)
                if stp_conf >= supervised_threshold:
                    pass  # high confidence — auto-file
                else:
                    return ChequeWorkflowResult(
                        instrument_id=inp.instrument_id,
                        bank_id=inp.bank_id,
                        decision="HUMAN_REVIEW",
                        rationale=f"stp_selective_threshold_not_met (confidence={stp_conf:.3f})",
                        shap_values=decision_result.shap_values,
                        stp_eligible=True,
                        ai_recommendation="CONFIRM",
                    )

            elif stp_mode == "SUPERVISED":
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    decision="HUMAN_REVIEW",
                    rationale="stp_supervised_mode",
                    shap_values=decision_result.shap_values,
                    stp_eligible=True,
                    ai_recommendation="CONFIRM",
                )

            else:  # FULL_MANUAL (or unknown — conservative default)
                return ChequeWorkflowResult(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    decision="HUMAN_REVIEW",
                    rationale="stp_mode_full_manual",
                    shap_values=decision_result.shap_values,
                    stp_eligible=True,
                    ai_recommendation="CONFIRM",
                )

        # Step 9: Sub-Member Bank activities (only for sub-member-tagged instruments)
        sub_member_id = mock_results.get("sub_member_id")
        sub_member_notified = False
        ledger_updated = False

        if sub_member_id:
            # Map workflow decision to clearing bucket
            decision_to_bucket = {
                "STP_CONFIRM": "STP_PASS",
                "STP_RETURN": "STP_RETURN",
                "HUMAN_REVIEW": "EYEBALL",
                "FRAUD_HOLD": "FRAUD_HOLD",
            }
            bucket = decision_to_bucket.get(decision_result.decision, "EYEBALL")

            # Notify sub-member on returns or fraud holds
            if decision_result.decision in ("STP_RETURN", "FRAUD_HOLD"):
                await notify_sub_member_return(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    sub_member_id=sub_member_id,
                    return_reason=decision_result.rationale,
                    bucket=bucket,
                    amount_range=mock_results.get("amount_range", "₹[<1L]"),
                    cheque_number_suffix=inp.cheque_number[-4:],
                )
                sub_member_notified = True

            # Always emit ledger update for sub-member instruments
            await emit_batch_ledger_update(
                bank_id=inp.bank_id,
                sub_member_id=sub_member_id,
                session_date=mock_results.get("session_date", ""),
                clearing_session=mock_results.get("clearing_session", "MORNING"),
                bucket=bucket,
            )
            ledger_updated = True

        log.info(
            "cheque_workflow.complete",
            instrument_id=inp.instrument_id,
            bank_id=inp.bank_id,
            decision=decision_result.decision,
        )

        return ChequeWorkflowResult(
            instrument_id=inp.instrument_id,
            bank_id=inp.bank_id,
            decision=decision_result.decision,
            rationale=decision_result.rationale,
            shap_values=decision_result.shap_values,
            sub_member_notified=sub_member_notified,
            ledger_updated=ledger_updated,
        )

    async def run_shield_check(
        self,
        bank_id: str,
        sub_member_id: str,
        session_date: str,
        clearing_session: str,
        mock_shield_status: Optional[str] = None,
    ) -> dict:
        """
        Periodic shield check — represents what ReturnRateMonitor triggers on schedule.
        Calls check_return_rate_shield and returns the shield assessment.
        """
        return await check_return_rate_shield(
            bank_id=bank_id,
            sub_member_id=sub_member_id,
            session_date=session_date,
            clearing_session=clearing_session,
            mock_shield_status=mock_shield_status,
        )
