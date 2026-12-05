"""
OutwardScanWorkflow — CTS Presentee Bank outward clearing.

Orchestrates the scanner → MICR → CTS-2010 compliance → Vision LLM pipeline
for each physical cheque deposited by a customer.

Activity sequence:
  1. capture_image      — scanner adapter captures front + rear TIFF images
  2. extract_micr       — GOT-OCR2.0 extracts MICR line fields (scanner-side, not Vision)
  3. validate_cts2010   — CTS-2010 image compliance check (DPI, size, MICR zone)
  4. vision_llm         — Qwen2-VL sanity check: confirm amount_figures match scanner
                          On MISMATCH → spawns MismatchResolutionWorkflow child (ABANDON policy)
  5. write_audit        — Immudb audit (ALL terminal outcomes)

Lot assignment is NOT performed here. Accepted instruments land in PENDING_LOT state.
Lot grouping happens in ClearingSessionWorkflow when the operator opens a clearing slot
(AM / PM / EVE). A cheque scanned today may be submitted in tomorrow's session if today's
NGCH cutoff has already passed — lot assignment must be clearing-schedule–driven, not
tied to the physical scan event.

Terminal states: ACCEPTED | CTS_REJECTED | MISMATCH_HELD
Workflow ID: cts-outscan-{bank_id}-{pu_id}-{scan_id}  (pu_id optional for backward compat)

Phase 3 note: Vision LLM runs LAST because:
- Presentment: scanner is the authoritative source; Vision is a sanity cross-check.
- Cost: most cheques pass — skip Vision on CTS_REJECTED (no lot needed, no Vision needed).
- Drawee: Vision runs FIRST (different workflow) — trust Vision over scanner on inward side.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

import structlog
from pydantic import BaseModel, ConfigDict
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError
from temporalio.workflow import ParentClosePolicy

from modules.cts.pipeline.models import StepResult, build_digest

log = structlog.get_logger()

# ── Date validation helpers ───────────────────────────────────────────────────

_STALE_DAYS = 90   # RBI: cheques older than 3 months cannot be presented

from shared.utils.cheque_date import parse_cheque_date as _parse_cheque_date  # noqa: E402  (shared inward/outward)
from shared.utils.cheque_amount import parse_amount_figures  # noqa: E402
with workflow.unsafe.imports_passed_through():
    from shared.messages import get_message
    from modules.cts.outward_extracted import build_extracted_fields


def _validate_cheque_date(date_str):
    """
    Returns (ok: bool, violation: str | None).
    violation is None when date is valid.
    Non-string values (e.g. None, or missing attr) → UNDATED_CHEQUE.
    """
    from datetime import date as _date
    if not isinstance(date_str, str) or not date_str.strip():
        return False, "UNDATED_CHEQUE"
    parsed = _parse_cheque_date(date_str)
    if parsed is None:
        return False, "UNDATED_CHEQUE"
    today = _date.today()
    if parsed > today:
        return False, "POST_DATED_CHEQUE"
    if (today - parsed).days > _STALE_DAYS:
        return False, "STALE_CHEQUE"
    return True, None


_AI_RETRY = RetryPolicy(
    maximum_attempts=2,
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
)
_INFRA_RETRY = RetryPolicy(
    maximum_attempts=3,
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=1.5,
)
_AUDIT_RETRY = RetryPolicy(
    maximum_attempts=0,   # 0 = unlimited in Temporal Python SDK
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(minutes=5),
)


class OutwardScanInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    scan_id: str
    instrument_id: str
    bank_id: str
    bank_ifsc: str
    session_id: str
    image_front_url: str
    image_rear_url: str
    pu_id: Optional[str] = None         # Phase 3: Processing Unit identifier
    branch_id: Optional[str] = None     # Phase 3: originating branch (EEH session)
    cheque_number: str = ""

    # Image quality metrics — reported by the scanner OEM software / upstream
    # capture pipeline (out of this workflow's scope; see ScanResult in
    # modules/cts/scanner/models.py for the hardware-native equivalents).
    # Optional and additive (non-breaking per api-versioning.md): if absent,
    # validate_cts2010 fails closed rather than fabricating a pass.
    front_dpi: Optional[int] = None
    rear_dpi: Optional[int] = None
    front_colour_depth: Optional[int] = None
    rear_colour_depth: Optional[int] = None
    front_file_size_kb: Optional[float] = None
    rear_file_size_kb: Optional[float] = None

    # CR-120 hardware MICR — when present, triggers the new single-pass
    # vision_extract_and_check path (no GOT-OCR2 call on outward side).
    micr_hardware_raw: Optional[str] = None

    # Payee / beneficiary details — from deposit slip (kiosk digital entry, teller
    # counter, or rear-image OCR). If payee_account_number is present, validate_payee_account
    # runs before CTS-2010 compliance. On CBS_UNAVAILABLE, workflow continues degraded
    # so the IET window is never blocked by a CBS outage.
    payee_account_number: Optional[str] = None    # KBL account number of the depositing customer
    payee_name_from_slip: Optional[str] = None    # name as written on deposit slip / cheque back
    payee_mobile: Optional[str] = None            # optional; for teller notification only
    rear_image_ocr_required: bool = False         # True → run extract_rear_payee_details first

    # NGCH metadata cross-check fields (Item 6) — filled at deposit registration.
    # Optional and additive: if absent, cross-check degrades gracefully to PROCEED.
    registered_drawee_ifsc: Optional[str] = None   # IFSC of drawee bank (from teller entry)
    registered_amount_str: Optional[str] = None    # amount entered at deposit (decimal string)

    # UV scanner image bundle — populated by DropFolderWatcher when scanner has UV lamp.
    # Both optional: standard non-UV scanners omit them; workflow skips those checks.
    image_front_gray_url: Optional[str] = None     # front grayscale — alteration detection
    image_uv_url: Optional[str] = None             # UV wavelength — security feature verification

    # Bank-level payee account status routing policy — populated by the trigger
    # from config_service.get_cts_config(bank_id) before starting the workflow.
    # Values: "HUMAN_REVIEW" (default) | "AUTO_RETURN"
    # CLOSED is always AUTO_RETURN regardless of these fields.
    outward_frozen_payee_action: str = "HUMAN_REVIEW"
    outward_dormant_payee_action: str = "HUMAN_REVIEW"
    outward_npa_payee_action: str = "HUMAN_REVIEW"


class OutwardScanResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    outcome: str                        # "ACCEPTED" | "CTS_REJECTED" | "MISMATCH_HELD"
    scan_id: str
    bank_id: str
    instrument_id: str
    micr_line: Optional[str] = None
    lot_number: Optional[str] = None
    violations: Optional[list[str]] = None
    audit_written: bool = False
    pu_id: Optional[str] = None         # Phase 3: PU that processed this instrument
    mismatch_id: Optional[str] = None   # Phase 3: set when outcome=MISMATCH_HELD
    mismatch_fields: Optional[list[str]] = None   # Phase 3: fields that mismatched
    instrument_category: str = "CHEQUE"           # "CHEQUE" | "DEMAND_DRAFT" — from ocr_extract


with workflow.unsafe.imports_passed_through():
    from modules.cts.outward_release import HELD_OUTCOMES as _HELD_OUTCOMES

_HELD = "__HELD__"   # sentinel: instrument held for human repair (see _persist_instrument)


@workflow.defn
class OutwardScanWorkflow:
    async def _open_review(self, inp, reason: str, context: dict) -> None:
        """Durable human-review queue item for a held instrument (never breaks the workflow)."""
        from modules.cts.workflows.activities.review_queue_activities import (
            OpenReviewItemInput, open_review_item,
        )
        try:
            await workflow.execute_activity(
                open_review_item,
                OpenReviewItemInput(
                    bank_id=inp.bank_id, direction="OUTWARD", instrument_id=inp.instrument_id,
                    workflow_id=f"cts-outreview-{inp.bank_id}-{inp.instrument_id}",
                    parent_workflow_id=f"cts-outscan-{inp.bank_id}-{inp.scan_id}",
                    escalation_reason=reason, context=context,
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )
        except Exception:  # noqa: BLE001 - queue write must never fail clearing
            pass

    def workflow_id(self, bank_id: str, scan_id: str, pu_id: Optional[str] = None) -> str:
        if pu_id:
            return f"cts-outscan-{bank_id}-{pu_id}-{scan_id}"
        return f"cts-outscan-{bank_id}-{scan_id}"

    def generate_mismatch_id(self, bank_id: str, scan_id: str) -> str:
        """Deterministic mismatch ID — same scan_id always produces same mismatch_id."""
        return f"MM-{bank_id}-{scan_id}"

    @workflow.run
    async def run(self, inp: OutwardScanInput) -> OutwardScanResult:
        """Production Temporal @workflow.run entry point."""
        from modules.cts.workflows.activities.outward_scan_activities import (
            record_outward_scan_event, RecordScanEventInput,
        )
        self._outward_steps: list[StepResult] = []
        self._extracted: dict = {}
        self._capture: dict = {}
        _started_at = workflow.now().timestamp()
        wf_id = workflow.info().workflow_id

        # Wrap _run_impl so record_outward_scan_event always executes even on failure.
        # Without this, an uncaught exception in _run_impl causes the workflow to exit
        # before the try/except blocks below, leaving no DB row for the instrument.
        _impl_exc: Optional[Exception] = None
        try:
            result = await self._run_impl(inp)
        except Exception as exc:
            _impl_exc = exc
            result = OutwardScanResult(
                outcome="WORKFLOW_ERROR",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
                violations=[f"workflow_error:{str(exc)[:200]}"],
            )

        # Branch monitor event (best-effort — never fail scan for event recording)
        try:
            micr_suffix = (result.micr_line or "")[-4:] or None
            await workflow.execute_activity(
                record_outward_scan_event,
                RecordScanEventInput(
                    bank_id=inp.bank_id,
                    scan_id=inp.scan_id,
                    instrument_id=inp.instrument_id,
                    branch_id=getattr(inp, "branch_id", None),
                    session_id=getattr(inp, "session_id", None),
                    micr_suffix=micr_suffix if micr_suffix else None,
                    amount_range=self._extracted.get("amount_figures"),
                    payee_display=self._extracted.get("payee"),
                    extracted_fields=self._extracted,
                    outcome=result.outcome,
                    lot_id=result.lot_number,
                    mismatch_id=result.mismatch_id,
                    mismatch_fields=result.mismatch_fields,
                    reject_reason=(result.violations[0] if result.violations else None),
                    instrument_category=result.instrument_category,
                ),
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=_INFRA_RETRY,
            )
            self._outward_steps.append(StepResult(step_id="branch_monitor", outcome="PASS"))
        except Exception:
            self._outward_steps.append(StepResult(step_id="branch_monitor", outcome="DEGRADED"))

        # A held cheque has no instrument record: keep what Human Review needs to release it.
        if workflow.patched("outward-held-capture") and result.outcome in _HELD_OUTCOMES:
            try:
                await self._record_held(inp, result)
            except Exception:  # noqa: BLE001 - the hold itself must stand even if this fails
                log.warning("outward_scan_workflow.held_capture_failed",
                            instrument_id=inp.instrument_id, bank_id=inp.bank_id)
                self._outward_steps.append(StepResult(step_id="held_capture", outcome="DEGRADED"))

        # Persist InstrumentDigest to cts.agent_decisions (best-effort — non-blocking)
        try:
            from modules.cts.workflows.activities.persist_decision import (
                PersistDecisionInput, persist_agent_decision,
            )
            _decided_at = workflow.now().timestamp()
            _digest = build_digest(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                pipeline="OUTWARD",
                workflow_id=wf_id,
                started_at=_started_at,
                decided_at=_decided_at,
                final_decision=result.outcome,
                accumulated_steps=list(self._outward_steps),
            )
            await workflow.execute_activity(
                persist_agent_decision,
                PersistDecisionInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    workflow_id=wf_id,
                    decision=result.outcome,
                    decision_reason=(result.violations[0] if result.violations else "ACCEPTED"),
                    fraud_score=0.0,
                    shap_values={},
                    processing_started_at=_started_at,
                    processing_completed_at=_decided_at,
                    steps_digest=_digest.model_dump(),
                    registry_version=_digest.registry_version,
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=_AUDIT_RETRY,
            )
        except Exception as exc:
            log.warning("outward_scan_workflow.persist_digest_failed",
                        instrument_id=inp.instrument_id, bank_id=inp.bank_id, error=str(exc))

        if _impl_exc is not None:
            raise _impl_exc
        return result

    async def _run_impl(self, inp: OutwardScanInput) -> OutwardScanResult:
        """
        Core scan logic — delegated from run() so event recording wraps all paths.

        capture_image / drop-folder parsing / MinIO upload happen upstream of
        this workflow (see module docstring) — image_front_url/image_rear_url
        already point at uploaded images by the time this runs.
        """
        from modules.cts.workflows.activities.ocr import ocr_extract, OCRActivityInput
        from modules.cts.workflows.activities.outward_scan_activities import (
            validate_cts2010, CTS2010ValidationInput,
            run_vision_presentment_check, VisionPresentmentCheckInput,
            vision_extract_and_check, VisionExtractAndCheckInput,
        )
        from modules.cts.workflows.activities.write_audit import WriteAuditInput, write_audit
        from modules.cts.workflows.mismatch_resolution_workflow import (
            MismatchResolutionWorkflow, MismatchInput,
        )

        # ---------------------------------------------------------------------------
        # CR-120 path: hardware MICR present — skip GOT-OCR2, use single Qwen2-VL call
        # Legacy path: no hardware MICR — keep original ocr_extract → vision flow
        # ---------------------------------------------------------------------------
        if inp.micr_hardware_raw:
            return await self._run_cr120_path(inp, validate_cts2010, CTS2010ValidationInput,
                                               vision_extract_and_check, VisionExtractAndCheckInput,
                                               write_audit, WriteAuditInput,
                                               MismatchResolutionWorkflow, MismatchInput)

        # --- Legacy path (drop-folder / no hardware MICR) ---
        # Step 1+2: MICR + amount extraction via GOT-OCR2
        ocr_result = await workflow.execute_activity(
            ocr_extract,
            OCRActivityInput(
                image_url=inp.image_front_url,
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=_AI_RETRY,
        )
        micr_line = ocr_result.micr_line
        self._extracted = build_extracted_fields(
            payee=getattr(ocr_result, "payee", None), amount_figures=ocr_result.amount_figures,
            date=getattr(ocr_result, "date", None), micr_line=micr_line,
            account_number=getattr(ocr_result, "account_number", None))
        instrument_category = ocr_result.instrument_category
        scanner_amount_str = ocr_result.amount_figures
        self._capture = {"micr": micr_line, "amount": scanner_amount_str, "date": getattr(ocr_result, "date", None)}
        # Normalised numeric form ("10,00,000/-" -> "1000000"); None when OCR text is not an amount.
        _amt = parse_amount_figures(scanner_amount_str)
        scanner_amount_norm = str(_amt) if _amt is not None else None
        quality_score = None if ocr_result.degraded else ocr_result.overall_confidence
        _ocr_engines = getattr(ocr_result, "ocr_engines_used", [])
        _indic_ks = getattr(ocr_result, "indic_ocr_kill_switch_active", False)
        self._outward_steps.append(StepResult(
            step_id="ocr_extract",
            outcome="DEGRADED" if ocr_result.degraded else "PASS",
            score=quality_score,
        ))

        # Emit CTS_KILL_SWITCH_APPLIED if IndicOCR was bypassed by kill switch.
        if _indic_ks:
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(
                    event_type="CTS_KILL_SWITCH_APPLIED",
                    bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id,
                    payload={
                        "scope": "indic_ocr",
                        "mode": "KC",
                        "scan_id": inp.scan_id,
                        "ocr_engines_used": _ocr_engines,
                    },
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=_AUDIT_RETRY,
            )

        # Step 1.5: Date validation — stale / post-dated / undated cheques handled here.
        date_ok, date_violation = _validate_cheque_date(getattr(ocr_result, "date", None))
        self._outward_steps.append(StepResult(
            step_id="date_validate",
            outcome="PASS" if date_ok else "FAIL",
            reason=date_violation if not date_ok else None,
        ))
        if not date_ok:
            log.info("outward_scan_workflow.date_issue",
                     scan_id=inp.scan_id, bank_id=inp.bank_id,
                     violation=date_violation, date_extracted=getattr(ocr_result, "date", None))
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(
                    event_type="CTS_OUT_DATE_INVALID",
                    bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id,
                    payload={"scan_id": inp.scan_id, "violation": date_violation},
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=_AUDIT_RETRY,
            )
            if date_violation == "POST_DATED_CHEQUE":
                # Post-dated: physical cheque accepted; Temporal holds until maturity.
                from modules.cts.workflows.postdated_hold_workflow import (
                    PostDatedHoldWorkflow, PostDatedHoldInput, make_hold_workflow_id,
                )
                from datetime import date as _date
                release_date = _parse_cheque_date(getattr(ocr_result, "date", "") or "")
                if release_date is None:
                    release_date = _date.today()   # safe fallback — hold won't sleep
                hold_id = make_hold_workflow_id(inp.bank_id, inp.instrument_id)
                await workflow.start_child_workflow(
                    PostDatedHoldWorkflow.run,
                    PostDatedHoldInput(
                        instrument_id=inp.instrument_id,
                        bank_id=inp.bank_id,
                        release_date=release_date,
                        original_workflow_data={
                            "instrument_id": inp.instrument_id,
                            "bank_id": inp.bank_id,
                            "image_front_url": inp.image_front_url,
                        },
                    ),
                    id=hold_id,
                    parent_close_policy=workflow.ParentClosePolicy.ABANDON,
                )
                self._outward_steps.append(StepResult(
                    step_id="post_dated_hold",
                    outcome="PASS",
                    reason=get_message("CTS_POSTDATEDHOLDWORKFLOW_SPAWNED"),
                ))
                return OutwardScanResult(
                    outcome="POST_DATED_HELD",
                    scan_id=inp.scan_id,
                    bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id,
                    micr_line=micr_line, instrument_category=instrument_category,
                    violations=["POST_DATED_CHEQUE"],
                    audit_written=True,
                    pu_id=inp.pu_id,
                )
            return OutwardScanResult(
                outcome="CTS_REJECTED",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
                micr_line=micr_line, instrument_category=instrument_category,
                violations=[date_violation],
                audit_written=True,
                pu_id=inp.pu_id,
            )

        # Step 2.05: Cheque de-duplication — reject BEFORE any lot admission
        # Uses MICR code (bank+branch) + cheque_number for a globally unique key.
        # Redis TTL = 18 months; YugabyteDB persistence is caller's responsibility via audit write.
        if micr_line and inp.cheque_number:
            from modules.cts.workflows.activities.outward_scan_activities import (
                check_cheque_dedup, ChequeDedupInput,
            )
            dedup_result = await workflow.execute_activity(
                check_cheque_dedup,
                ChequeDedupInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    micr_line=micr_line, instrument_category=instrument_category,
                    cheque_number=inp.cheque_number,
                    presented_at=workflow.now().isoformat(),
                ),
                start_to_close_timeout=timedelta(seconds=5),
                retry_policy=_INFRA_RETRY,
            )
            self._outward_steps.append(StepResult(
                step_id="cheque_dedup",
                outcome="FAIL" if dedup_result.is_duplicate else "PASS",
                reason="DUPLICATE_CHEQUE" if dedup_result.is_duplicate else None,
            ))
            if dedup_result.is_duplicate:
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(
                        event_type="CTS_OUT_DUPLICATE_CHEQUE",
                        bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id,
                        payload={
                            "scan_id": inp.scan_id,
                            "cheque_number": inp.cheque_number[-4:],
                            "original_instrument_id": dedup_result.original_instrument_id or "unknown",
                        },
                    ),
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=_AUDIT_RETRY,
                )
                return OutwardScanResult(
                    outcome="CTS_REJECTED",
                    scan_id=inp.scan_id,
                    bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id,
                    micr_line=micr_line, instrument_category=instrument_category,
                    violations=["DUPLICATE_CHEQUE"],
                    audit_written=True,
                    pu_id=inp.pu_id,
                )

        # Step 2.1: Rear-image OCR → extract payee account + name + mobile
        # Runs whenever a rear image is present (rear_image_ocr_required is also honoured
        # for legacy callers, but the standard path is: image present → always OCR it).
        if inp.image_rear_url:
            from modules.cts.workflows.activities.outward_scan_activities import (
                extract_rear_payee_details, RearPayeeExtractionInput,
            )
            rear = await workflow.execute_activity(
                extract_rear_payee_details,
                RearPayeeExtractionInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    image_rear_url=inp.image_rear_url,
                ),
                start_to_close_timeout=timedelta(seconds=60),
                retry_policy=_AI_RETRY,
            )
            self._outward_steps.append(StepResult(
                step_id="rear_ocr",
                outcome="PASS",
                extra={"account_extracted": bool(rear.account_number)},
            ))
            # Merge rear OCR into payee fields — never override what teller already entered
            updates: dict = {}
            if not inp.payee_account_number and rear.account_number:
                updates["payee_account_number"] = rear.account_number
            if not inp.payee_name_from_slip and rear.depositor_name:
                updates["payee_name_from_slip"] = rear.depositor_name
            if not inp.payee_mobile and rear.mobile_number:
                updates["payee_mobile"] = rear.mobile_number
            if updates:
                inp = inp.model_copy(update=updates)
            self._capture["account"] = inp.payee_account_number

        # Step 2.2: Payee account validation — Account Vault first, CBS on miss / for name match
        if inp.payee_account_number:
            from modules.cts.workflows.activities.outward_scan_activities import (
                validate_payee_account, PayeeValidationInput,
            )
            payee_result = await workflow.execute_activity(
                validate_payee_account,
                PayeeValidationInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    payee_account_number=inp.payee_account_number,
                    payee_name_from_slip=inp.payee_name_from_slip,
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=_INFRA_RETRY,
            )
            # Payee Name for the reviewer = CBS holder of the deposit-slip account (plain text by
            # bank-owner decision). Best-effort: never changes the outcome of the validation.
            try:
                from modules.cts.workflows.activities.drawee_name import PayeeNameInput
                await workflow.execute_activity(
                    "record_payee_name",
                    PayeeNameInput(payee_account_number=inp.payee_account_number,
                                   bank_id=inp.bank_id, instrument_id=inp.instrument_id),
                    start_to_close_timeout=timedelta(seconds=10),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
            except Exception:
                workflow.logger.warning("record_payee_name failed; continuing without a CBS payee name")
            _payee_ok = payee_result.outcome in ("PROCEED", "CBS_UNAVAILABLE", "NAME_MATCH")
            self._outward_steps.append(StepResult(
                step_id="payee_validate",
                outcome="PASS" if _payee_ok else "FAIL",
                reason=payee_result.outcome if not _payee_ok else None,
            ))
            if payee_result.outcome == "ACCOUNT_NOT_FOUND":
                log.info("outward_scan_workflow.payee_not_found",
                         scan_id=inp.scan_id, bank_id=inp.bank_id,
                         account_last4=inp.payee_account_number[-4:])
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(event_type="CTS_OUT_PAYEE_NOT_FOUND", bank_id=inp.bank_id,
                                    instrument_id=inp.instrument_id,
                                    payload={"scan_id": inp.scan_id,
                                             "account_last4": inp.payee_account_number[-4:]}),
                    start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                )
                return OutwardScanResult(
                    outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                    violations=["PAYEE_ACCOUNT_NOT_FOUND"], audit_written=True, pu_id=inp.pu_id,
                )
            if payee_result.outcome == "ACCOUNT_INACTIVE":
                acct_status = payee_result.account_status or "UNKNOWN"
                # CLOSED → always auto-return (account no longer exists).
                # FROZEN / DORMANT / NPA → bank-level policy from inp (populated by trigger
                # via config_service.get_cts_config). Default: HUMAN_REVIEW.
                _policy_map = {
                    "FROZEN":  inp.outward_frozen_payee_action,
                    "DORMANT": inp.outward_dormant_payee_action,
                    "NPA":     inp.outward_npa_payee_action,
                }
                action = "AUTO_RETURN" if acct_status == "CLOSED" else _policy_map.get(acct_status, "HUMAN_REVIEW")
                log.info("outward_scan_workflow.payee_inactive",
                         scan_id=inp.scan_id, bank_id=inp.bank_id,
                         account_status=acct_status, action=action)
                if action == "HUMAN_REVIEW":
                    await workflow.execute_activity(
                        write_audit,
                        WriteAuditInput(event_type="CTS_OUT_PAYEE_INACTIVE_HELD", bank_id=inp.bank_id,
                                        instrument_id=inp.instrument_id,
                                        payload={"scan_id": inp.scan_id,
                                                 "account_status": acct_status, "action": "HUMAN_REVIEW"}),
                        start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                    )
                    await self._open_review(inp, f"PAYEE_ACCOUNT_{acct_status}", {"account_status": acct_status})
                    return OutwardScanResult(
                        outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                        violations=[f"PAYEE_ACCOUNT_{acct_status}"],
                        mismatch_fields=["payee_account_status"],
                        audit_written=True, pu_id=inp.pu_id,
                    )
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(event_type="CTS_OUT_PAYEE_INACTIVE", bank_id=inp.bank_id,
                                    instrument_id=inp.instrument_id,
                                    payload={"scan_id": inp.scan_id,
                                             "account_status": acct_status, "action": "AUTO_RETURN"}),
                    start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                )
                return OutwardScanResult(
                    outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                    violations=[f"PAYEE_ACCOUNT_{acct_status}"],
                    audit_written=True, pu_id=inp.pu_id,
                )
            if payee_result.outcome == "NAME_MISMATCH":
                # Name mismatch → human review (not outright rejection; teller can override)
                log.info("outward_scan_workflow.payee_name_mismatch",
                         scan_id=inp.scan_id, bank_id=inp.bank_id,
                         score=payee_result.name_match_score)
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(event_type="CTS_OUT_PAYEE_NAME_MISMATCH", bank_id=inp.bank_id,
                                    instrument_id=inp.instrument_id,
                                    payload={"scan_id": inp.scan_id,
                                             "name_match_score": payee_result.name_match_score,
                                             "payee_display": payee_result.payee_display}),
                    start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                )
                await self._open_review(inp, "PAYEE_NAME_MISMATCH",
                                        {"name_match_score": payee_result.name_match_score})
                return OutwardScanResult(
                    outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                    violations=["PAYEE_NAME_MISMATCH"], audit_written=True, pu_id=inp.pu_id,
                    mismatch_fields=["payee_name"],
                )
            # CBS_UNAVAILABLE → proceed degraded; vault says account exists; teller notified via UI flag

        # Step 2.5: NGCH metadata cross-check — MICR band vs registered instrument metadata
        from modules.cts.workflows.activities.ngch_metadata_cross_check import (
            cross_check_ngch_metadata, NGCHMetadataCrossCheckInput,
        )
        xcheck_result = await workflow.execute_activity(
            cross_check_ngch_metadata,
            NGCHMetadataCrossCheckInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                micr_line=micr_line, instrument_category=instrument_category,
                registered_cheque_number=inp.cheque_number or None,
                ifsc_from_ocr=ocr_result.ifsc_code,
                registered_drawee_ifsc=inp.registered_drawee_ifsc,
                registered_amount_str=inp.registered_amount_str,
                amount_from_ocr=scanner_amount_str,
            ),
            start_to_close_timeout=timedelta(seconds=5),
            retry_policy=_INFRA_RETRY,
        )
        self._outward_steps.append(StepResult(
            step_id="ngch_cross_check",
            outcome="FAIL" if xcheck_result.outcome == "HUMAN_REVIEW" else "PASS",
            reason=str(xcheck_result.mismatch_fields) if xcheck_result.outcome == "HUMAN_REVIEW" else None,
        ))
        if xcheck_result.outcome == "HUMAN_REVIEW":
            log.info(
                "outward_scan_workflow.ngch_metadata_mismatch",
                scan_id=inp.scan_id, bank_id=inp.bank_id,
                mismatches=xcheck_result.mismatch_fields,
            )
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(
                    event_type="CTS_OUT_NGCH_METADATA_MISMATCH",
                    bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                    payload={
                        "scan_id": inp.scan_id,
                        "mismatch_fields": xcheck_result.mismatch_fields,
                    },
                ),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                violations=[f"NGCH_METADATA_MISMATCH:{f}" for f in xcheck_result.mismatch_fields],
                audit_written=True, pu_id=inp.pu_id,
            )
        # DEGRADED → proceed optimistically (MICR parse failure is not clearing-blocking)

        # Step 3: CTS-2010 compliance
        compliance_result = await workflow.execute_activity(
            validate_cts2010,
            CTS2010ValidationInput(
                instrument_id=inp.instrument_id,
                cheque_number=inp.cheque_number,
                bank_id=inp.bank_id,
                front_dpi=inp.front_dpi,
                rear_dpi=inp.rear_dpi,
                front_colour_depth=inp.front_colour_depth,
                rear_colour_depth=inp.rear_colour_depth,
                front_file_size_kb=inp.front_file_size_kb,
                rear_file_size_kb=inp.rear_file_size_kb,
                front_iqa_score=quality_score,
                rear_iqa_score=quality_score,
                micr_band_score=quality_score,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_INFRA_RETRY,
        )

        self._outward_steps.append(StepResult(
            step_id="cts2010_compliance",
            outcome="PASS" if compliance_result.is_compliant else "FAIL",
            reason=str(compliance_result.violations) if not compliance_result.is_compliant else None,
        ))
        if not compliance_result.is_compliant:
            log.info("outward_scan_workflow.cts_rejected",
                     scan_id=inp.scan_id, bank_id=inp.bank_id,
                     violations=compliance_result.violations)
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(event_type="CTS_OUT_CTS2010_FAIL", bank_id=inp.bank_id,
                                instrument_id=inp.instrument_id,
                                payload={"violations": compliance_result.violations,
                                         "scan_id": inp.scan_id}),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                violations=list(compliance_result.violations), audit_written=True, pu_id=inp.pu_id,
            )

        # Step 3.5: detect_signatures — presence check only (outward never validates vs vault)
        from modules.cts.workflows.activities.detect_signatures import (
            detect_signatures, DetectSignaturesInput,
        )
        sig_detect = await workflow.execute_activity(
            detect_signatures,
            DetectSignaturesInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                image_url=inp.image_front_url,
            ),
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=_AI_RETRY,
        )
        self._outward_steps.append(StepResult(
            step_id="sig_detect",
            outcome="FAIL" if sig_detect.outcome == "ABSENT" else ("DEGRADED" if sig_detect.outcome == "DEGRADED" else "PASS"),
        ))
        if sig_detect.outcome == "ABSENT":
            log.info("outward_scan_workflow.signature_absent",
                     scan_id=inp.scan_id, bank_id=inp.bank_id)
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(event_type="CTS_OUT_SIGNATURE_ABSENT", bank_id=inp.bank_id,
                                instrument_id=inp.instrument_id,
                                payload={"scan_id": inp.scan_id, "violation": "SIGNATURE_ABSENT"}),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                violations=["SIGNATURE_ABSENT"], audit_written=True, pu_id=inp.pu_id,
            )
        # DEGRADED → proceed optimistically; do not block lot on AI failure.
        # Fraud flags → outward bank does not validate signatures; logged by drawee inward.

        # Step 3.6: CTS-2010 security feature presence (void pantograph, ₹ symbol, micro-lettering)
        from modules.cts.workflows.activities.security_features import (
            check_security_features, SecurityFeaturesInput,
        )
        sec_result = await workflow.execute_activity(
            check_security_features,
            SecurityFeaturesInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                image_url=inp.image_front_url,
                smb_id=inp.smb_id if hasattr(inp, "smb_id") else None,
            ),
            start_to_close_timeout=timedelta(seconds=120),
            retry_policy=_AI_RETRY,
        )
        self._outward_steps.append(StepResult(
            step_id="security_features",
            outcome="FAIL" if sec_result.outcome == "HUMAN_REVIEW" else ("DEGRADED" if sec_result.outcome == "DEGRADED" else "PASS"),
            reason=str(sec_result.missing_features) if sec_result.outcome == "HUMAN_REVIEW" else None,
        ))
        if sec_result.outcome == "HUMAN_REVIEW":
            log.info(
                "outward_scan_workflow.security_features_missing",
                scan_id=inp.scan_id, bank_id=inp.bank_id,
                missing=sec_result.missing_features,
            )
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(
                    event_type="CTS_OUT_SECURITY_FEATURES_MISSING",
                    bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                    payload={
                        "scan_id": inp.scan_id,
                        "missing_features": sec_result.missing_features,
                    },
                ),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=None,
                violations=[f"SECURITY_FEATURE_ABSENT:{f}" for f in sec_result.missing_features],
                audit_written=True, pu_id=inp.pu_id,
            )
        # DEGRADED → proceed optimistically (AI failure never blocks physical clearing)

        # Step 4: Vision cross-check (lot assignment deferred to ClearingSessionWorkflow)
        vision_result = None
        if scanner_amount_norm is not None:
            vision_result = await workflow.execute_activity(
                run_vision_presentment_check,
                VisionPresentmentCheckInput(
                    instrument_id=inp.instrument_id, image_front_url=inp.image_front_url,
                    scanner_amount_str=scanner_amount_norm, cheque_amount=float(scanner_amount_norm),
                    bank_id=inp.bank_id,
                ),
                start_to_close_timeout=timedelta(seconds=120), retry_policy=_AI_RETRY,
            )

        if vision_result is not None:
            self._outward_steps.append(StepResult(
                step_id="vision_crosscheck",
                outcome="FAIL" if vision_result.has_mismatch else "PASS",
                extra={"mismatch_fields": vision_result.mismatch_fields if vision_result.has_mismatch else []},
            ))
        if vision_result is not None and vision_result.has_mismatch:
            self._outward_steps.append(StepResult(
                step_id="mismatch_spawn",
                outcome="PASS",
                reason=get_message("CTS_MISMATCHRESOLUTIONWORKFLOW_SPAWNED"),
            ))
            return await self._spawn_mismatch(
                inp, None, micr_line,
                scanner_amount_norm or "", vision_result.vision_amount_str or "",
                vision_result.mismatch_fields,
                write_audit, WriteAuditInput, MismatchResolutionWorkflow, MismatchInput,
                instrument_category=instrument_category,
            )

        log.info("outward_scan_workflow.accepted_pending_lot",
                 scan_id=inp.scan_id, bank_id=inp.bank_id)
        lot_id, _viol = await self._persist_instrument(
            inp, micr_line, scanner_amount_norm or scanner_amount_str, getattr(ocr_result, "date", None))
        if lot_id is _HELD:
            return OutwardScanResult(
                outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                micr_line=micr_line, instrument_category=instrument_category, lot_number=None, violations=[_viol], mismatch_fields=["micr_line"],
                audit_written=True, pu_id=inp.pu_id)
        await workflow.execute_activity(
            write_audit,
            WriteAuditInput(event_type="CTS_OUT_INSTRUMENT_PENDING", bank_id=inp.bank_id,
                            instrument_id=inp.instrument_id,
                            payload={
                                "scan_id": inp.scan_id,
                                "lot_number": None,
                                "ocr_engines_used": _ocr_engines,
                                "indic_ocr_kill_switch_active": _indic_ks,
                            }),
            start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
        )
        self._outward_steps.append(StepResult(step_id="audit_write", outcome="PASS"))
        return OutwardScanResult(
            outcome="ACCEPTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
            instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category, lot_number=lot_id,
            violations=None, audit_written=True, pu_id=inp.pu_id,
        )

    async def _record_held(self, inp, result) -> None:
        from modules.cts.workflows.activities.persist_outward_instrument import (
            PersistOutwardInstrumentInput, RecordHeldInput, record_outward_held,
        )
        seen = getattr(self, "_capture", {})
        parsed_date = _parse_cheque_date(seen.get("date") or "")
        parsed_amt = parse_amount_figures(seen.get("amount"))
        capture = PersistOutwardInstrumentInput(
            bank_id=inp.bank_id, instrument_id=inp.instrument_id, scan_id=inp.scan_id,
            bank_ifsc=inp.bank_ifsc, session_id=inp.session_id, branch_id=inp.branch_id, pu_id=inp.pu_id,
            micr_line=result.micr_line or seen.get("micr") or inp.micr_hardware_raw or "",
            cheque_number=inp.cheque_number,
            amount_str=str(parsed_amt) if parsed_amt is not None else None,
            cheque_date=parsed_date.isoformat() if parsed_date is not None else None,
            registered_drawee_ifsc=inp.registered_drawee_ifsc,
            image_front_url=inp.image_front_url, image_rear_url=inp.image_rear_url,
            image_front_gray_url=inp.image_front_gray_url, front_dpi=inp.front_dpi,
            payee_account_number=seen.get("account") or inp.payee_account_number,
        )
        violation = (result.violations or result.mismatch_fields or [result.outcome])[0]
        await workflow.execute_activity(
            record_outward_held, RecordHeldInput(capture=capture, violation=violation),
            start_to_close_timeout=timedelta(seconds=15), retry_policy=_INFRA_RETRY,
        )

    async def _persist_instrument(self, inp, micr_line, amount_str, date_str):
        """Write the full outward record + lot assignment on ACCEPT. Returns (lot_id, None), or (_HELD, violation)
        when the MICR / amount / date cannot be turned into a presentable instrument (held for human repair).
        Other failures raise (Temporal retries, then the run() wrapper reports WORKFLOW_ERROR) — never silent."""
        from modules.cts.workflows.activities.persist_outward_instrument import (
            persist_outward_instrument, PersistOutwardInstrumentInput,
        )
        parsed_date = _parse_cheque_date(date_str or "")
        parsed_amt = parse_amount_figures(amount_str)
        try:
            res = await workflow.execute_activity(
            persist_outward_instrument,
            PersistOutwardInstrumentInput(
                bank_id=inp.bank_id, instrument_id=inp.instrument_id, scan_id=inp.scan_id,
                bank_ifsc=inp.bank_ifsc, session_id=inp.session_id, branch_id=inp.branch_id, pu_id=inp.pu_id,
                micr_line=micr_line or "", cheque_number=inp.cheque_number,
                amount_str=str(parsed_amt) if parsed_amt is not None else None,
                cheque_date=parsed_date.isoformat() if parsed_date is not None else None,
                registered_drawee_ifsc=inp.registered_drawee_ifsc,
                image_front_url=inp.image_front_url, image_rear_url=inp.image_rear_url,
                image_front_gray_url=inp.image_front_gray_url, front_dpi=inp.front_dpi,
                payee_account_number=inp.payee_account_number,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=_INFRA_RETRY,
            )
        except ActivityError as exc:
            cause = getattr(exc, "cause", None)
            kind = getattr(cause, "type", None)
            if kind not in ("MICR_UNPARSEABLE", "INSTRUMENT_DATA_MISSING"):
                raise
            violation = "MICR_UNREADABLE" if kind == "MICR_UNPARSEABLE" else "INSTRUMENT_DATA_MISSING"
            self._outward_steps.append(StepResult(step_id="persist_instrument", outcome="FAIL", reason=violation))
            await self._open_review(inp, violation, {"micr_line_masked": (micr_line or "")[-4:]})
            return _HELD, violation
        self._outward_steps.append(StepResult(step_id="persist_instrument", outcome="PASS"))
        return res.lot_id, None

    async def _run_cr120_path(
        self, inp: "OutwardScanInput",
        validate_cts2010, CTS2010ValidationInput,
        vision_extract_and_check, VisionExtractAndCheckInput,
        write_audit, WriteAuditInput,
        MismatchResolutionWorkflow, MismatchInput,
    ) -> "OutwardScanResult":
        """
        CR-120 path: hardware MICR provided by scanner agent.

        Step 1 — validate_cts2010 (DPI/colour from OutwardScanInput; IQA defaults
                  to 1.0 because the scanner's double-feed detection and hardware
                  capture already guarantee image quality).
        Step 2 — vision_extract_and_check (single Qwen2-VL call: field extraction
                  + alteration check + optional hardware MICR cross-validation).

        Lot assignment is deferred — accepted instruments enter PENDING_LOT state.
        """
        # CR-120 hardware guarantees image quality at capture — use 1.0 as IQA default
        # when scanner-provided metric fields are absent from OutwardScanInput.
        iqa_default = 1.0
        compliance_result = await workflow.execute_activity(
            validate_cts2010,
            CTS2010ValidationInput(
                instrument_id=inp.instrument_id,
                cheque_number=inp.cheque_number,
                bank_id=inp.bank_id,
                front_dpi=inp.front_dpi,
                rear_dpi=inp.rear_dpi,
                front_colour_depth=inp.front_colour_depth,
                rear_colour_depth=inp.rear_colour_depth,
                front_file_size_kb=inp.front_file_size_kb,
                rear_file_size_kb=inp.rear_file_size_kb,
                front_iqa_score=iqa_default,
                rear_iqa_score=iqa_default,
                micr_band_score=iqa_default,
            ),
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=_INFRA_RETRY,
        )

        if not compliance_result.is_compliant:
            log.info("outward_scan_workflow.cr120.cts_rejected",
                     scan_id=inp.scan_id, bank_id=inp.bank_id,
                     violations=compliance_result.violations)
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(event_type="CTS_OUT_CTS2010_FAIL", bank_id=inp.bank_id,
                                instrument_id=inp.instrument_id,
                                payload={"violations": compliance_result.violations,
                                         "scan_id": inp.scan_id, "path": "cr120"}),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                lot_number=None, violations=list(compliance_result.violations),
                audit_written=True, pu_id=inp.pu_id,
            )

        # Step 1.5 (CR-120): Payee account validation — same logic as legacy path
        if inp.payee_account_number:
            from modules.cts.workflows.activities.outward_scan_activities import (
                validate_payee_account, PayeeValidationInput,
            )
            payee_cr = await workflow.execute_activity(
                validate_payee_account,
                PayeeValidationInput(
                    instrument_id=inp.instrument_id,
                    bank_id=inp.bank_id,
                    payee_account_number=inp.payee_account_number,
                    payee_name_from_slip=inp.payee_name_from_slip,
                ),
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=_INFRA_RETRY,
            )
            if payee_cr.outcome == "ACCOUNT_NOT_FOUND":
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(event_type="CTS_OUT_PAYEE_NOT_FOUND", bank_id=inp.bank_id,
                                    instrument_id=inp.instrument_id,
                                    payload={"scan_id": inp.scan_id, "path": "cr120",
                                             "account_last4": inp.payee_account_number[-4:]}),
                    start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                )
                return OutwardScanResult(
                    outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                    lot_number=None, violations=["PAYEE_ACCOUNT_NOT_FOUND"],
                    audit_written=True, pu_id=inp.pu_id,
                )
            if payee_cr.outcome == "ACCOUNT_INACTIVE":
                acct_status = payee_cr.account_status or "UNKNOWN"
                _policy_map = {
                    "FROZEN":  inp.outward_frozen_payee_action,
                    "DORMANT": inp.outward_dormant_payee_action,
                    "NPA":     inp.outward_npa_payee_action,
                }
                action = "AUTO_RETURN" if acct_status == "CLOSED" else _policy_map.get(acct_status, "HUMAN_REVIEW")
                log.info("outward_scan_workflow.payee_inactive",
                         scan_id=inp.scan_id, bank_id=inp.bank_id,
                         account_status=acct_status, action=action, path="cr120")
                if action == "HUMAN_REVIEW":
                    await workflow.execute_activity(
                        write_audit,
                        WriteAuditInput(event_type="CTS_OUT_PAYEE_INACTIVE_HELD", bank_id=inp.bank_id,
                                        instrument_id=inp.instrument_id,
                                        payload={"scan_id": inp.scan_id, "path": "cr120",
                                                 "account_status": acct_status, "action": "HUMAN_REVIEW"}),
                        start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                    )
                    return OutwardScanResult(
                        outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                        lot_number=None, violations=[f"PAYEE_ACCOUNT_{acct_status}"],
                        mismatch_fields=["payee_account_status"],
                        audit_written=True, pu_id=inp.pu_id,
                    )
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(event_type="CTS_OUT_PAYEE_INACTIVE", bank_id=inp.bank_id,
                                    instrument_id=inp.instrument_id,
                                    payload={"scan_id": inp.scan_id, "path": "cr120",
                                             "account_status": acct_status, "action": "AUTO_RETURN"}),
                    start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                )
                return OutwardScanResult(
                    outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                    lot_number=None, violations=[f"PAYEE_ACCOUNT_{acct_status}"],
                    audit_written=True, pu_id=inp.pu_id,
                )
            if payee_cr.outcome == "NAME_MISMATCH":
                await workflow.execute_activity(
                    write_audit,
                    WriteAuditInput(event_type="CTS_OUT_PAYEE_NAME_MISMATCH", bank_id=inp.bank_id,
                                    instrument_id=inp.instrument_id,
                                    payload={"scan_id": inp.scan_id, "path": "cr120",
                                             "name_match_score": payee_cr.name_match_score}),
                    start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
                )
                return OutwardScanResult(
                    outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                    lot_number=None, violations=["PAYEE_NAME_MISMATCH"],
                    audit_written=True, pu_id=inp.pu_id, mismatch_fields=["payee_name"],
                )

        # Step 1.6 (CR-120): detect_signatures — presence only, same as legacy path
        from modules.cts.workflows.activities.detect_signatures import (
            detect_signatures, DetectSignaturesInput,
        )
        sig_detect_cr = await workflow.execute_activity(
            detect_signatures,
            DetectSignaturesInput(
                instrument_id=inp.instrument_id,
                bank_id=inp.bank_id,
                image_url=inp.image_front_url,
            ),
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=_AI_RETRY,
        )
        if sig_detect_cr.outcome == "ABSENT":
            log.info("outward_scan_workflow.cr120.signature_absent",
                     scan_id=inp.scan_id, bank_id=inp.bank_id)
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(event_type="CTS_OUT_SIGNATURE_ABSENT", bank_id=inp.bank_id,
                                instrument_id=inp.instrument_id,
                                payload={"scan_id": inp.scan_id, "path": "cr120",
                                         "violation": "SIGNATURE_ABSENT"}),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                lot_number=None, violations=["SIGNATURE_ABSENT"], audit_written=True,
                pu_id=inp.pu_id,
            )

        vision_result = await workflow.execute_activity(
            vision_extract_and_check,
            VisionExtractAndCheckInput(
                instrument_id=inp.instrument_id,
                image_front_url=inp.image_front_url,
                bank_id=inp.bank_id,
                micr_hardware_raw=inp.micr_hardware_raw,
            ),
            start_to_close_timeout=timedelta(seconds=120),
            retry_policy=_AI_RETRY,
        )

        self._extracted = build_extracted_fields(
            payee=vision_result.payee, amount_figures=vision_result.amount_figures,
            date=vision_result.date, micr_line=inp.micr_hardware_raw)
        self._capture = {"micr": inp.micr_hardware_raw, "amount": vision_result.amount_figures, "date": vision_result.date}
        if vision_result.outcome == "HUMAN_REVIEW":
            log.info("outward_scan_workflow.cr120.human_review",
                     scan_id=inp.scan_id, bank_id=inp.bank_id,
                     micr_mismatch=vision_result.micr_mismatch,
                     alteration=vision_result.alteration_detected)
            await workflow.execute_activity(
                write_audit,
                WriteAuditInput(event_type="CTS_OUT_HUMAN_REVIEW", bank_id=inp.bank_id,
                                instrument_id=inp.instrument_id,
                                payload={"scan_id": inp.scan_id, "lot_number": None,
                                         "micr_mismatch": vision_result.micr_mismatch,
                                         "alteration_detected": vision_result.alteration_detected}),
                start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
            )
            return OutwardScanResult(
                outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
                lot_number=None, violations=None, audit_written=True, pu_id=inp.pu_id,
                mismatch_fields=vision_result.mismatch_fields or [],
            )

        if vision_result.outcome == "MISMATCH":
            return await self._spawn_mismatch(
                inp, None, inp.micr_hardware_raw,
                vision_result.amount_figures or "",
                vision_result.amount_words or "",
                vision_result.mismatch_fields,
                write_audit, WriteAuditInput, MismatchResolutionWorkflow, MismatchInput,
                instrument_category=instrument_category,
            )

        # PROCEED — accepted, pending lot assignment at clearing session time
        lot_id, _viol = await self._persist_instrument(
            inp, inp.micr_hardware_raw, vision_result.amount_figures, vision_result.date)
        if lot_id is _HELD:
            return OutwardScanResult(
                outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                micr_line=inp.micr_hardware_raw, lot_number=None, violations=[_viol], mismatch_fields=["micr_line"],
                audit_written=True, pu_id=inp.pu_id)
        log.info("outward_scan_workflow.cr120.accepted_pending_lot",
                 scan_id=inp.scan_id, bank_id=inp.bank_id,
                 micr_validated=vision_result.micr_validated)
        await workflow.execute_activity(
            write_audit,
            WriteAuditInput(event_type="CTS_OUT_INSTRUMENT_PENDING", bank_id=inp.bank_id,
                            instrument_id=inp.instrument_id,
                            payload={"scan_id": inp.scan_id, "lot_number": None,
                                     "micr_validated": vision_result.micr_validated,
                                     "path": "cr120"}),
            start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
        )
        return OutwardScanResult(
            outcome="ACCEPTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
            instrument_id=inp.instrument_id, micr_line=inp.micr_hardware_raw,
            lot_number=lot_id, violations=None, audit_written=True, pu_id=inp.pu_id,
        )

    async def _spawn_mismatch(
        self, inp, lot_number, micr_line,
        scanner_amount_str, vision_amount_str, mismatch_fields,
        write_audit, WriteAuditInput, MismatchResolutionWorkflow, MismatchInput,
        instrument_category: str = "CHEQUE",
    ) -> "OutwardScanResult":
        mismatch_id = self.generate_mismatch_id(inp.bank_id, inp.scan_id)
        log.info("outward_scan_workflow.mismatch_held",
                 scan_id=inp.scan_id, bank_id=inp.bank_id, mismatch_id=mismatch_id,
                 mismatch_fields=mismatch_fields, lot_number=lot_number)
        await workflow.start_child_workflow(
            MismatchResolutionWorkflow.run,
            MismatchInput(
                mismatch_id=mismatch_id, bank_id=inp.bank_id,
                branch_id=inp.branch_id or "", scan_id=inp.scan_id,
                instrument_id=inp.instrument_id, pu_id=inp.pu_id or "",
                scanner_amount_str=scanner_amount_str,
                vision_amount_str=vision_amount_str,
                mismatch_fields=mismatch_fields, payee_display="",
                session_id=inp.session_id,
            ),
            id=f"cts-mismatch-{inp.bank_id}-{inp.branch_id or 'NA'}-{mismatch_id}",
            parent_close_policy=ParentClosePolicy.ABANDON,
        )
        await workflow.execute_activity(
            write_audit,
            WriteAuditInput(event_type="CTS_OUT_MISMATCH_HELD", bank_id=inp.bank_id,
                            instrument_id=inp.instrument_id,
                            payload={"mismatch_id": mismatch_id,
                                     "mismatch_fields": mismatch_fields,
                                     "lot_number": lot_number}),
            start_to_close_timeout=timedelta(seconds=15), retry_policy=_AUDIT_RETRY,
        )
        return OutwardScanResult(
            outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
            instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
            lot_number=lot_number, violations=None, audit_written=True, pu_id=inp.pu_id,
            mismatch_id=mismatch_id, mismatch_fields=list(mismatch_fields),
        )

    async def run_with_mocks(
        self,
        inp: OutwardScanInput,
        mock_results: dict,
    ) -> OutwardScanResult:
        """
        Testable orchestration. In production this is a Temporal @workflow.run method.
        mock_results replaces each activity call result.

        Phase 3 keys:
          "micr"       — MICR extraction result
          "compliance" — CTS-2010 compliance result
          "lot"        — lot assignment result
          "vision_llm" — Vision LLM result (optional — not accessed on CTS_REJECTED path)
          "audit"      — audit write result
        """
        # Step 1+2: MICR extraction (capture + extract combined in mock)
        micr_result = mock_results["micr"]
        micr_line = getattr(micr_result, "micr_line", None)
        _raw_ic = getattr(micr_result, "instrument_category", "CHEQUE")
        instrument_category = _raw_ic if _raw_ic in ("CHEQUE", "DEMAND_DRAFT") else "CHEQUE"

        # Step 1.5: Date validation — stale / post-dated / undated cheques handled here.
        date_str = getattr(micr_result, "date", None)
        date_ok, date_violation = _validate_cheque_date(date_str)
        if not date_ok:
            log.info("outward_scan_workflow.date_issue",
                     scan_id=inp.scan_id, bank_id=inp.bank_id,
                     violation=date_violation, date_extracted=date_str)
            if date_violation == "POST_DATED_CHEQUE":
                # Post-dated: valid instrument — hold it, don't reject.
                # In run_with_mocks(), no child workflow is started; caller should observe
                # POST_DATED_HELD outcome and treat the instrument as held by the branch.
                await self._write_audit(mock_results, "POST_DATED_HELD", inp)
                return OutwardScanResult(
                    outcome="POST_DATED_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                    instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                    lot_number=None, violations=["POST_DATED_CHEQUE"], audit_written=True,
                    pu_id=getattr(inp, "pu_id", None),
                )
            await self._write_audit(mock_results, "CTS_REJECTED", inp)
            return OutwardScanResult(
                outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                lot_number=None, violations=[date_violation], audit_written=True,
                pu_id=getattr(inp, "pu_id", None),
            )

        # Step 2.2: Payee account validation (optional mock — skipped when payee_account_number absent)
        if inp.payee_account_number:
            payee_result = mock_results.get("payee")
            if payee_result is not None:
                if getattr(payee_result, "outcome", "PROCEED") == "ACCOUNT_NOT_FOUND":
                    log.info("outward_scan_workflow.payee_not_found",
                             scan_id=inp.scan_id, bank_id=inp.bank_id,
                             account_last4=inp.payee_account_number[-4:])
                    await self._write_audit(mock_results, "CTS_REJECTED", inp)
                    return OutwardScanResult(
                        outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                        lot_number=None, violations=["PAYEE_ACCOUNT_NOT_FOUND"],
                        audit_written=True, pu_id=getattr(inp, "pu_id", None),
                    )
                if getattr(payee_result, "outcome", "PROCEED") == "ACCOUNT_INACTIVE":
                    acct_status = getattr(payee_result, "account_status", "UNKNOWN")
                    # CLOSED is always auto-returned — account no longer exists.
                    # FROZEN / DORMANT / NPA are bank-level policy (Layer 3):
                    #   outward_frozen_payee_action / outward_dormant_payee_action / outward_npa_payee_action
                    # Default: HUMAN_REVIEW — the teller should not make this call.
                    _policy_map = {
                        "FROZEN":  inp.outward_frozen_payee_action,
                        "DORMANT": inp.outward_dormant_payee_action,
                        "NPA":     inp.outward_npa_payee_action,
                    }
                    if acct_status == "CLOSED":
                        action = "AUTO_RETURN"
                    else:
                        action = _policy_map.get(acct_status, "HUMAN_REVIEW")
                    log.info("outward_scan_workflow.payee_inactive",
                             scan_id=inp.scan_id, bank_id=inp.bank_id,
                             account_status=acct_status, action=action)
                    if action == "HUMAN_REVIEW":
                        await self._write_audit(mock_results, "MISMATCH_HELD", inp)
                        return OutwardScanResult(
                            outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                            instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                            lot_number=None,
                            violations=[f"PAYEE_ACCOUNT_{acct_status}"],
                            mismatch_fields=["payee_account_status"],
                            audit_written=True, pu_id=getattr(inp, "pu_id", None),
                        )
                    # AUTO_RETURN path
                    await self._write_audit(mock_results, "CTS_REJECTED", inp)
                    return OutwardScanResult(
                        outcome="CTS_REJECTED", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                        lot_number=None, violations=[f"PAYEE_ACCOUNT_{acct_status}"],
                        audit_written=True, pu_id=getattr(inp, "pu_id", None),
                    )
                if getattr(payee_result, "outcome", "PROCEED") == "NAME_MISMATCH":
                    log.info("outward_scan_workflow.payee_name_mismatch",
                             scan_id=inp.scan_id, bank_id=inp.bank_id,
                             score=getattr(payee_result, "name_match_score", None))
                    await self._write_audit(mock_results, "MISMATCH_HELD", inp)
                    return OutwardScanResult(
                        outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                        lot_number=None, violations=["PAYEE_NAME_MISMATCH"],
                        audit_written=True, pu_id=getattr(inp, "pu_id", None),
                        mismatch_fields=["payee_name"],
                    )

        # Step 2.5: NGCH metadata cross-check (optional mock — defaults to PROCEED)
        xcheck_result = mock_results.get("cross_check")
        if xcheck_result is not None and getattr(xcheck_result, "outcome", "PROCEED") == "HUMAN_REVIEW":
            await self._write_audit(mock_results, "CTS_REJECTED", inp)
            return OutwardScanResult(
                outcome="CTS_REJECTED",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
                micr_line=micr_line, instrument_category=instrument_category,
                lot_number=None,
                violations=[f"NGCH_METADATA_MISMATCH:{f}" for f in getattr(xcheck_result, "mismatch_fields", [])],
                audit_written=True,
                pu_id=inp.pu_id,
            )

        # Step 3: CTS-2010 compliance validation
        compliance_result = mock_results["compliance"]

        if not compliance_result.is_compliant:
            log.info(
                "outward_scan_workflow.cts_rejected",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                violations=compliance_result.violations,
            )
            # Audit — write for ALL outcomes; vision_llm skipped (no lot assigned)
            await self._write_audit(mock_results, "CTS_REJECTED", inp)
            return OutwardScanResult(
                outcome="CTS_REJECTED",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
                micr_line=micr_line, instrument_category=instrument_category,
                lot_number=None,
                violations=list(compliance_result.violations),
                audit_written=True,
                pu_id=inp.pu_id,
            )

        # Step 3.5: Front-gray alteration detection — only when gray image was captured.
        # Graceful degradation: model unavailable (degraded=True) → proceed, never block.
        if inp.image_front_gray_url:
            alteration_result = mock_results.get("alteration")
            if alteration_result is not None:
                if alteration_result.alteration_detected and not alteration_result.degraded:
                    altered = getattr(alteration_result, "altered_fields", ["unknown"])
                    log.info("outward_scan_workflow.alteration_detected",
                             scan_id=inp.scan_id, bank_id=inp.bank_id,
                             altered_fields=altered)
                    await self._write_audit(mock_results, "MISMATCH_HELD", inp)
                    return OutwardScanResult(
                        outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                        lot_number=None,
                        violations=[f"ALTERATION_DETECTED:{f}" for f in altered],
                        audit_written=True, pu_id=getattr(inp, "pu_id", None),
                        mismatch_fields=list(altered),
                    )
                # degraded or no alteration → proceed

        # Step 3.6: UV security check — only when UV image was captured by scanner.
        # Failure (uv_security_passed=False, not degraded) → MISMATCH_HELD for teller review.
        # Degraded (UV lamp absent/offline) → proceed optimistically.
        if inp.image_uv_url:
            uv_result = mock_results.get("uv")
            if uv_result is not None:
                if not uv_result.uv_security_passed and not uv_result.degraded:
                    log.info("outward_scan_workflow.uv_security_failed",
                             scan_id=inp.scan_id, bank_id=inp.bank_id,
                             uv_risk_score=getattr(uv_result, "uv_risk_score", None))
                    await self._write_audit(mock_results, "MISMATCH_HELD", inp)
                    return OutwardScanResult(
                        outcome="MISMATCH_HELD", scan_id=inp.scan_id, bank_id=inp.bank_id,
                        instrument_id=inp.instrument_id, micr_line=micr_line, instrument_category=instrument_category,
                        lot_number=None,
                        violations=["UV_SECURITY_FAILED"],
                        audit_written=True, pu_id=getattr(inp, "pu_id", None),
                        mismatch_fields=["uv_security"],
                    )
                # degraded or passed → proceed

        # Step 4: Vision LLM sanity cross-check (lot assignment deferred to ClearingSessionWorkflow)
        # In production: workflow.execute_activity(run_vision_presentment_check, ...)
        # with queue=cts-vision-l1 (cascade to l2 on low confidence or high-value)
        vision_result = mock_results.get("vision_llm")

        if vision_result is not None and vision_result.has_mismatch:
            mismatch_id = self.generate_mismatch_id(inp.bank_id, inp.scan_id)
            log.info(
                "outward_scan_workflow.mismatch_held",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                mismatch_id=mismatch_id,
                mismatch_fields=vision_result.mismatch_fields,
            )
            # In production: spawn MismatchResolutionWorkflow as child with ABANDON policy
            # The child workflow persists independently — parent records the mismatch_id
            await self._write_audit(mock_results, "MISMATCH_HELD", inp)
            return OutwardScanResult(
                outcome="MISMATCH_HELD",
                scan_id=inp.scan_id,
                bank_id=inp.bank_id,
                instrument_id=inp.instrument_id,
                micr_line=micr_line, instrument_category=instrument_category,
                lot_number=None,
                violations=None,
                audit_written=True,
                pu_id=inp.pu_id,
                mismatch_id=mismatch_id,
                mismatch_fields=list(vision_result.mismatch_fields),
            )

        # Vision matched (or no vision step) → ACCEPTED (pending lot at clearing session time)
        log.info(
            "outward_scan_workflow.accepted_pending_lot",
            scan_id=inp.scan_id,
            bank_id=inp.bank_id,
        )
        await self._write_audit(mock_results, "ACCEPTED", inp)
        return OutwardScanResult(
            outcome="ACCEPTED",
            scan_id=inp.scan_id,
            bank_id=inp.bank_id,
            instrument_id=inp.instrument_id,
            micr_line=micr_line, instrument_category=instrument_category,
            lot_number=None,
            violations=None,
            audit_written=True,
            pu_id=inp.pu_id,
        )

    async def _write_audit(self, mock_results: dict, outcome: str, inp: OutwardScanInput) -> None:
        audit_result = mock_results.get("audit")  # noqa: F841 — Temporal activity in production
        log.info(
            "outward_scan_workflow.audit_written",
            outcome=outcome,
            scan_id=inp.scan_id,
            bank_id=inp.bank_id,
        )
