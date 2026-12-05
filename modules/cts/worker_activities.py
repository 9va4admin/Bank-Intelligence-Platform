"""
BoundCTSActivities — worker-level dependency injection for CTS activities.

Every CTS activity function takes its real external dependency (CBS
connector, Redis client, Immudb client, Kafka producer, vLLM cascade
orchestrator, OPA client, signature/PPS vault, Bloom filter, LotManager)
as a `=None` keyword default — by design, so the activity's own
graceful-degradation path (see .claude/rules/temporal.md) is exercised
whenever a dependency genuinely isn't available. Until this file, nothing
ever supplied a real instance: Worker() always registered the bare
functions, so every activity ran with every dependency at its None
default in any real Temporal execution — decorators and dispatch were
fixed in three prior commits on this branch, but nothing behind them was
real yet.

functools.partial does NOT work for this: Temporal's Worker() inspects a
registered callable for @activity.defn metadata attached to the
underlying function object, and a partial-wrapped callable doesn't expose
it (confirmed empirically against the installed temporalio version — see
project memory "production wiring campaign"). The correct, supported
pattern is activities as bound methods on a class instance: this class
holds the real, already-connected dependencies, and each method is
decorated @activity.defn(name="<original activity's registered name>")
so Temporal dispatches to it under the exact same name every workflow
already calls via workflow.execute_activity(original_free_function, ...)
— Temporal resolves activities by name string, not Python object
identity (already proven throughout this branch's tests by every
@activity.defn(name="...") test double).

Each real dependency is constructed independently with its own
try/except in build_bound_activities(): one bank's CBS being unreachable
at worker startup must never prevent Redis/Kafka/Immudb from coming up
too, and every one of these dependencies already has its own None-safe
graceful-degradation path inside the activity it's injected into. A
dependency that fails to construct is logged at WARNING and left None —
never silent, never a startup crash.

Explicitly NOT wired here (flagged, not faked — see project memory):
  - model/explainer (score_fraud's XGBoost + SHAP) and model
    (verify_signature's Siamese network): no trained model artifact or
    loader exists anywhere in the repo. This is a data-science delivery
    gap, not a wiring gap — already degrades to a documented rule-based
    fallback (fraud.py) with SHAP always populated.
  - smb_proxy: designed as an external Go binary/MCP service, not built
    in this repo. Already degrades to the local vault.
"""
from __future__ import annotations

from typing import Any, Optional

import structlog
from temporalio import activity

# Input/result types imported at module level so Temporal's get_type_hints()
# can resolve the string annotations produced by `from __future__ import
# annotations` — TYPE_CHECKING imports would be invisible at runtime and
# cause Temporal to fall back to plain-dict deserialization.
from modules.cts.workflows.activities.alteration import AlterationActivityInput
from modules.cts.workflows.activities.feedback_activities import (
    FeedbackSignalResult,
    MicrFeedbackInput,
    PayeeFeedbackInput,
    RetrainJobResult,
    RetrainThresholdResult,
    ShadowEvalResult,
    accumulate_corpus_entry as _fa_accumulate_corpus_entry,
    check_retrain_threshold as _fa_check_retrain_threshold,
    dispatch_retrain_job as _fa_dispatch_retrain_job,
    emit_micr_feedback_signal as _fa_emit_micr_feedback_signal,
    emit_payee_feedback_signal as _fa_emit_payee_feedback_signal,
    promote_model as _fa_promote_model,
    run_shadow_evaluation as _fa_run_shadow_evaluation,
)
from modules.cts.workflows.activities.cbs import CBSActivityInput
from modules.cts.workflows.activities.decision import DecisionInput
from modules.cts.workflows.activities.fraud import FraudActivityInput
from modules.cts.workflows.activities.kill_switch_lookup import KillSwitchLookupInput, KillSwitchLookupResult
from modules.cts.kill_switch.vision_ai_kill_switch import KillSwitchStatus
from modules.cts.workflows.activities.ngch_filer import NGCHFilerInput
from modules.cts.workflows.activities.ocr import OCRActivityInput
from modules.cts.workflows.activities.outward_scan_activities import (
    LotAssignmentInput,
    VisionPresentmentCheckInput,
)
from modules.cts.workflows.activities.pps import PPSActivityInput
from modules.cts.workflows.activities.signature import SignatureActivityInput
from modules.cts.workflows.activities.stop_payment import StopPaymentActivityInput
from modules.cts.workflows.activities.persist_decision import PersistDecisionInput
from modules.cts.workflows.activities.write_audit import WriteAuditInput
from modules.cts.workflows.activities.inward_batch_activities import (
    ParseInwardBatchInput,
    parse_inward_batch as _parse_inward_batch,
    UploadInstrumentImagesInput,
    upload_instrument_images as _upload_instrument_images,
)
from modules.cts.workflows.activities.insert_inward_instrument import (
    InsertInwardInstrumentInput,
    insert_inward_instrument as _insert_inward_instrument,
)
from modules.cts.workflows.activities.leaf_lifecycle import (
    LeafLifecycleResult,
    MarkLeafPaidInput,
    MarkLeafPresentedInput,
    MarkLeafReturnedInput,
    mark_leaf_paid as _ll_mark_leaf_paid,
    mark_leaf_presented as _ll_mark_leaf_presented,
    mark_leaf_returned as _ll_mark_leaf_returned,
)
from modules.cts.workflows.human_review_workflow import HumanReviewInput
from modules.cts.workflows.mismatch_resolution_workflow import (
    PersistMismatchHoldInput, PublishMismatchHoldInput, ResolveMismatchDbInput,
)

log = structlog.get_logger()


class BoundCTSActivities:
    def __init__(
        self,
        *,
        bank_id: str,
        cbs_connector: Any = None,
        redis_client: Any = None,
        immudb_client: Any = None,
        event_producer: Any = None,
        ngch_adapter: Any = None,
        opa_client: Any = None,
        signature_vault: Any = None,
        account_vault: Any = None,
        embedding_model: Any = None,
        pps_vault: Any = None,
        bloom_client: Any = None,
        orchestrator: Any = None,
        fraud_vllm_client: Any = None,
        fraud_model: Any = None,
        fraud_explainer: Any = None,
        vision_vllm_client: Any = None,
        config_service: Any = None,
        db_pool: Any = None,
        hsm_signer: Any = None,
        minio_client: Any = None,
        cheque_leaf_vault: Any = None,
        lot_store: Any = None,
        dispatcher: Any = None,
        alert_auditor: Any = None,
        delivery_engine: Any = None,
        routing_service: Any = None,
    ) -> None:
        self._routing_service = routing_service   # decides who an alert is for (policies, on-call, schedules); None -> the flat settings
        self._delivery_engine = delivery_engine   # outbox DeliveryEngine; None -> alerts are sent directly
        self._alert_auditor = alert_auditor   # AlertAuditor: intent/outcome records around every alert send
        self._dispatcher = dispatcher     # NotificationDispatcher (email); None when SMTP is not configured
        self._bank_id = bank_id
        self._cbs_connector = cbs_connector
        self._redis_client = redis_client
        self._immudb_client = immudb_client
        self._event_producer = event_producer
        self._ngch_adapter = ngch_adapter
        self._opa_client = opa_client
        self._signature_vault = signature_vault
        self._account_vault = account_vault
        self._embedding_model = embedding_model
        self._pps_vault = pps_vault
        self._bloom_client = bloom_client
        self._orchestrator = orchestrator
        self._fraud_vllm_client = fraud_vllm_client
        self._fraud_model = fraud_model
        self._fraud_explainer = fraud_explainer
        self._vllm_client = vision_vllm_client
        self._config_service = config_service
        self._db_pool = db_pool
        self._hsm_signer = hsm_signer
        self._minio_client = minio_client
        self._cheque_leaf_vault = cheque_leaf_vault
        self._lot_store = lot_store
        # LotManager is stateful/in-memory per clearing session (see
        # modules/cts/lot/manager.py) — cached by (bank_ifsc, session_id) so
        # sequential lot numbers are correct across a session's many
        # instruments, not one fresh (and therefore always-first-lot)
        # manager per activity call.
        self._lot_managers: dict[tuple[str, str], Any] = {}

    def _get_or_create_lot_manager(self, bank_ifsc: str, session_id: str):
        from datetime import datetime, timezone
        from modules.cts.lot.manager import LotManager

        key = (bank_ifsc, session_id)
        if key not in self._lot_managers:
            self._lot_managers[key] = LotManager(
                bank_ifsc=bank_ifsc,
                clearing_date=datetime.now(timezone.utc),
                clearing_slot=session_id,
            )
        return self._lot_managers[key]

    # ------------------------------------------------------------------
    # CBS-backed
    # ------------------------------------------------------------------

    @activity.defn(name="check_cbs_balance")
    async def check_cbs_balance(self, inp: CBSActivityInput):
        from modules.cts.workflows.activities.cbs import check_cbs_balance as _real
        return await _real(inp, cbs_connector=self._cbs_connector)

    @activity.defn(name="check_account_status")
    async def check_account_status(self, inp: CBSActivityInput):
        from modules.cts.workflows.activities.cbs import check_account_status as _real
        return await _real(inp, cbs_connector=self._cbs_connector)

    @activity.defn(name="record_drawee_name")
    async def record_drawee_name(self, inp):
        from modules.cts.workflows.activities.drawee_name import DraweeNameInput, record_drawee_name as _real
        if isinstance(inp, dict):
            inp = DraweeNameInput(**inp)
        cipher = await _get_name_cipher(self._config_service)
        if self._db_pool is None:
            return await _real(inp, cbs_connector=self._cbs_connector, db_conn=None, cipher=cipher)
        async with self._db_pool.acquire() as conn:
            result = await _real(inp, cbs_connector=self._cbs_connector, db_conn=conn, cipher=cipher)
            from modules.cts.instrument_record import link_branch
            await link_branch(conn, inp.bank_id, inp.instrument_id)   # for cheques not ingested from a batch file
            return result

    @activity.defn(name="classify_bucket")
    async def classify_bucket(self, inp):
        """Which review bucket a cheque belongs to (best-effort: a lookup that fails degrades, never raises)."""
        from modules.cts.workflows.activities.classify_bucket import ClassifyBucketInput, classify_bucket as _real
        if isinstance(inp, dict):
            inp = ClassifyBucketInput(**inp)
        pepper = await _get_pii_pepper(self._config_service, inp.bank_id) or None
        if self._db_pool is None:
            return await _real(inp, cbs_connector=self._cbs_connector, db_conn=None, pepper=pepper)
        async with self._db_pool.acquire() as conn:
            return await _real(inp, cbs_connector=self._cbs_connector, db_conn=conn, pepper=pepper)

    @activity.defn(name="sip_hold_check")
    async def sip_hold_check(self, inp):
        """Should this system decision wait for a reviewer? Any fault answers no (never delays a filing)."""
        from modules.cts.workflows.activities.classify_bucket import SipHoldInput, sip_hold_check as _real
        if isinstance(inp, dict):
            inp = SipHoldInput(**inp)
        return await _real(inp, db_pool=self._db_pool, redis_client=self._redis_client)

    @activity.defn(name="check_image_quality")
    async def check_image_quality(self, inp):
        from modules.cts.workflows.activities.image_quality import IQAInput, check_image_quality as _real
        if isinstance(inp, dict):
            inp = IQAInput(**inp)
        return await _real(inp, config_service=self._config_service)

    @activity.defn(name="record_payee_name")
    async def record_payee_name(self, inp):
        from modules.cts.workflows.activities.drawee_name import PayeeNameInput, record_payee_name as _real
        if isinstance(inp, dict):
            inp = PayeeNameInput(**inp)
        cipher = await _get_name_cipher(self._config_service)
        if self._db_pool is None:
            return await _real(inp, cbs_connector=self._cbs_connector, db_conn=None, cipher=cipher)
        async with self._db_pool.acquire() as conn:
            return await _real(inp, cbs_connector=self._cbs_connector, db_conn=conn, cipher=cipher)

    @activity.defn(name="load_signatures_from_cbs")
    async def load_signatures_from_cbs(self, bank_id: str):
        from modules.cts.workflows.vault_sync_workflow import load_signatures_from_cbs as _real
        return await _real(bank_id, cbs_connector=self._cbs_connector)

    @activity.defn(name="load_pps_from_cbs")
    async def load_pps_from_cbs(self, bank_id: str):
        from modules.cts.workflows.vault_sync_workflow import load_pps_from_cbs as _real
        return await _real(bank_id, cbs_connector=self._cbs_connector)

    # ------------------------------------------------------------------
    # Signature / PPS vaults (Redis-backed)
    # ------------------------------------------------------------------

    @activity.defn(name="lookup_pps")
    async def lookup_pps(self, inp: PPSActivityInput):
        from modules.cts.workflows.activities.pps import lookup_pps as _real
        from modules.cts import vault_misses
        vault = vault_misses.Watched(self._pps_vault)
        result = await _real(inp, vault=vault)
        if vault_misses.is_miss(vault.miss_reason, getattr(result, "outcome", "")):
            await vault_misses.record(self._db_pool, bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                                      account_number=inp.account_number, vault_type="PPS", reason=vault.miss_reason,
                                      routed_to=result.outcome)
        return result

    @activity.defn(name="detect_signatures")
    async def detect_signatures(self, inp):
        from modules.cts.workflows.activities.detect_signatures import (
            detect_signatures as _real, DetectSignaturesInput,
        )
        if isinstance(inp, dict):
            inp = DetectSignaturesInput(**inp)
        return await _real(inp, vllm_client=self._vllm_client, config_service=self._config_service)

    @activity.defn(name="check_security_features")
    async def check_security_features(self, inp):
        # Bound method (single `inp` param) — a bare activity with extra
        # DI params makes Temporal drop type hints and pass a dict.
        from modules.cts.workflows.activities.security_features import (
            check_security_features as _real, SecurityFeaturesInput,
        )
        if isinstance(inp, dict):
            inp = SecurityFeaturesInput(**inp)
        return await _real(inp, vllm_client=self._vllm_client, config_service=self._config_service)

    @activity.defn(name="verify_signature")
    async def verify_signature(self, inp: SignatureActivityInput):
        from modules.cts.workflows.activities.signature import verify_signature as _real
        # smb_proxy intentionally omitted — external service, not built in
        # this repo yet (see module docstring). model intentionally
        # omitted — no trained Siamese network artifact exists.
        result = await _real(
            inp,
            vault=self._signature_vault,
            cbs_connector=self._cbs_connector,
            config_service=self._config_service,
            embedding_model=self._embedding_model,
        )
        # Provenance: say whether match_score came from a trained signature model. The generic ImageNet
        # stand-in is not one (measured: it accepts 53% of impostor pairs at the 0.85 threshold).
        em = self._embedding_model
        from modules.cts import vault_misses
        if vault_misses.is_miss(getattr(result, "miss_reason", None), getattr(result, "outcome", "")):
            await vault_misses.record(self._db_pool, bank_id=inp.bank_id, instrument_id=inp.instrument_id,
                                      account_number=inp.account_number, vault_type="SIGNATURE",
                                      reason=result.miss_reason, routed_to=result.outcome)
        if not hasattr(result, "model_copy"):
            return result
        return result.model_copy(update={
            "verifier": getattr(em, "MODEL_LABEL", None) or (type(em).__name__ if em is not None else None),
            "verifier_trained": bool(getattr(em, "trained", False)),
        })

    # ------------------------------------------------------------------
    # Redis vault sync (full + delta)
    # ------------------------------------------------------------------

    @activity.defn(name="warm_redis_vault")
    async def warm_redis_vault(self, bank_id: str, pepper: str, signature_records, pps_records):
        from modules.cts.workflows.vault_sync_workflow import warm_redis_vault as _real
        return await _real(bank_id, pepper, signature_records, pps_records, redis_client=self._redis_client)

    @activity.defn(name="verify_vault_integrity")
    async def verify_vault_integrity(self, bank_id: str, pepper: str, sample_accounts):
        from modules.cts.workflows.vault_sync_workflow import verify_vault_integrity as _real
        return await _real(bank_id, pepper, sample_accounts, redis_client=self._redis_client)

    # ------------------------------------------------------------------
    # Stop payment (CBS + Bloom filter)
    # ------------------------------------------------------------------

    @activity.defn(name="check_stop_payment")
    async def check_stop_payment(self, inp: StopPaymentActivityInput):
        from modules.cts.workflows.activities.stop_payment import check_stop_payment as _real
        return await _real(inp, cbs_connector=self._cbs_connector, bloom_client=self._bloom_client)

    # ------------------------------------------------------------------
    # Delta vault sync (15-min stop-payment + canceled-leaf Bloom refresh)
    # ------------------------------------------------------------------

    @activity.defn(name="fetch_delta_stop_payments")
    async def fetch_delta_stop_payments(self, bank_id: str, window_minutes: int):
        from modules.cts.workflows.delta_vault_sync_workflow import fetch_delta_stop_payments as _real
        return await _real(bank_id, window_minutes, self._cbs_connector)

    @activity.defn(name="fetch_delta_canceled_leaves")
    async def fetch_delta_canceled_leaves(self, bank_id: str, window_minutes: int):
        from modules.cts.workflows.delta_vault_sync_workflow import fetch_delta_canceled_leaves as _real
        return await _real(bank_id, window_minutes, self._cbs_connector)

    @activity.defn(name="update_bloom_filter")
    async def update_bloom_filter(self, bank_id: str, stop_payment_deltas, canceled_leaf_deltas):
        from modules.cts.workflows.delta_vault_sync_workflow import update_bloom_filter as _real
        return await _real(bank_id, stop_payment_deltas, canceled_leaf_deltas, self._bloom_client)

    # ------------------------------------------------------------------
    # AI (vLLM L1/L2 cascade)
    # ------------------------------------------------------------------

    @activity.defn(name="ocr_extract")
    async def ocr_extract(self, inp: OCRActivityInput):
        from modules.cts.workflows.activities.ocr import ocr_extract as _real
        return await _real(inp, config_service=self._config_service, orchestrator=self._orchestrator)

    @activity.defn(name="detect_alteration")
    async def detect_alteration(self, inp: AlterationActivityInput, ks_lookup: Optional[KillSwitchLookupResult] = None):
        from modules.cts.workflows.activities.alteration import detect_alteration as _real
        from modules.cts.kill_switch.vision_ai_kill_switch import KillMode, KillScope
        # Workflow passes KillSwitchLookupResult (Pydantic) — convert to KillSwitchStatus dataclass here
        kill_switch_status: Optional[KillSwitchStatus] = None
        if ks_lookup is not None:
            if isinstance(ks_lookup, dict):
                ks_lookup = KillSwitchLookupResult(**ks_lookup)
            kill_switch_status = KillSwitchStatus(
                mode=KillMode(ks_lookup.mode),
                scope=KillScope(ks_lookup.scope) if ks_lookup.scope else None,
                smb_id=ks_lookup.smb_id,
            )
        return await _real(
            inp,
            kill_switch_status=kill_switch_status,
            immudb_client=self._immudb_client,
            orchestrator=self._orchestrator,
            config_service=self._config_service,
        )

    @activity.defn(name="score_fraud")
    async def score_fraud(self, inp: FraudActivityInput):
        from modules.cts.workflows.activities.fraud import score_fraud as _real
        # model/explainer are None unless cts.fraud_model_path points at a loadable artifact; the
        # activity's own rule-based fallback handles None (and a stand-in model labels itself synthetic).
        return await _real(inp, vllm_client=self._fraud_vllm_client, config_service=self._config_service,
                           model=self._fraud_model, explainer=self._fraud_explainer)

    @activity.defn(name="run_vision_presentment_check")
    async def run_vision_presentment_check(self, inp: VisionPresentmentCheckInput):
        from modules.cts.workflows.activities.outward_scan_activities import (
            run_vision_presentment_check as _real,
        )
        return await _real(inp, orchestrator=self._orchestrator, config_service=self._config_service)

    # ------------------------------------------------------------------
    # Decision / audit / NGCH filing
    # ------------------------------------------------------------------

    @activity.defn(name="synthesise_decision")
    async def synthesise_decision(self, inp: DecisionInput, config: dict, ks_lookup: Optional[KillSwitchLookupResult] = None):
        from modules.cts.workflows.activities.decision import synthesise_decision as _real
        from modules.cts.kill_switch.vision_ai_kill_switch import KillMode, KillScope
        if not config:
            config = await self._config_service.get_workflow_thresholds(inp.bank_id)
        # Workflow passes KillSwitchLookupResult (Pydantic) — convert to KillSwitchStatus dataclass here
        kill_switch_status: Optional[KillSwitchStatus] = None
        if ks_lookup is not None:
            if isinstance(ks_lookup, dict):
                ks_lookup = KillSwitchLookupResult(**ks_lookup)
            kill_switch_status = KillSwitchStatus(
                mode=KillMode(ks_lookup.mode),
                scope=KillScope(ks_lookup.scope) if ks_lookup.scope else None,
                smb_id=ks_lookup.smb_id,
            )
        return await _real(
            inp, config,
            kill_switch_status=kill_switch_status,
            immudb_client=self._immudb_client,
            opa_client=self._opa_client,
        )

    @activity.defn(name="write_audit")
    async def write_audit(self, inp: WriteAuditInput):
        from modules.cts.workflows.activities.write_audit import write_audit as _real
        return await _real(inp, immudb_client=self._immudb_client, hsm=self._hsm_signer)

    @activity.defn(name="file_to_ngch")
    async def file_to_ngch(self, inp: NGCHFilerInput):
        from modules.cts.workflows.activities.ngch_filer import file_to_ngch as _real
        result = await _real(inp, ngch_adapter=self._ngch_adapter, event_producer=self._event_producer)
        # Every filing path (straight-through, reviewer, deadline watchdog) passes here.
        from modules.cts.instrument_record import record_filing
        if self._db_pool is not None:
            try:
                async with self._db_pool.acquire() as conn:
                    await record_filing(conn, inp.bank_id, inp.instrument_id, inp.decision, result.acknowledgement_id)
            except Exception as exc:   # the cheque is already filed; a record failure must not fail the activity
                log.warning("file_to_ngch.record_failed", instrument_id=inp.instrument_id, error=str(exc))
        return result

    # ------------------------------------------------------------------
    # Kafka-backed notifications / mismatch hold
    # ------------------------------------------------------------------

    @activity.defn(name="push_to_review_queue")
    async def push_to_review_queue(self, inp: HumanReviewInput):
        from modules.cts.workflows.human_review_workflow import push_to_review_queue as _real
        return await _real(inp, event_producer=self._event_producer)

    @activity.defn(name="publish_mismatch_hold")
    async def publish_mismatch_hold(self, inp: PublishMismatchHoldInput):
        from modules.cts.workflows.mismatch_resolution_workflow import publish_mismatch_hold as _real
        return await _real(inp, event_producer=self._event_producer)

    # ------------------------------------------------------------------
    # Lot assignment (stateful, per-session)
    # ------------------------------------------------------------------

    @activity.defn(name="create_lot_entry")
    async def create_lot_entry(self, inp: LotAssignmentInput):
        from modules.cts.workflows.activities.outward_scan_activities import create_lot_entry as _real
        lot_manager = self._get_or_create_lot_manager(inp.bank_ifsc, inp.session_id)
        return await _real(inp, lot_manager=lot_manager)

    # ------------------------------------------------------------------
    # Kill switch (config_service only — cheap, no external I/O)
    # ------------------------------------------------------------------

    @activity.defn(name="get_kill_switch_status")
    async def get_kill_switch_status(self, inp: KillSwitchLookupInput):
        from modules.cts.workflows.activities.kill_switch_lookup import get_kill_switch_status as _real
        return await _real(inp, config_service=self._config_service)

    # ------------------------------------------------------------------
    # SMB forwarding hop (cts.smb_forwarding_log, cts.sub_member_banks)
    # ------------------------------------------------------------------

    @activity.defn(name="check_sub_member_suspension")
    async def check_sub_member_suspension(self, inp: dict):
        from modules.cts.workflows.activities.sub_member_suspension import check_sub_member_suspension as _real
        return await _real(inp, db=self._db_pool)

    @activity.defn(name="validate_smb_forwarding_window")
    async def validate_smb_forwarding_window(self, instrument_id, bank_id, sub_member_id, iet_deadline_utc):
        from modules.cts.workflows.activities.smb_forwarding_activities import (
            validate_smb_forwarding_window as _real,
        )
        return await _real(instrument_id, bank_id, sub_member_id, iet_deadline_utc, db=self._db_pool)

    @activity.defn(name="write_forwarding_log_start")
    async def write_forwarding_log_start(
        self, forwarding_id, instrument_id, bank_id, sub_member_id, micr_prefix_matched, iet_deadline_utc,
    ):
        from modules.cts.workflows.activities.smb_forwarding_activities import (
            write_forwarding_log_start as _real,
        )
        return await _real(
            forwarding_id, instrument_id, bank_id, sub_member_id, micr_prefix_matched,
            iet_deadline_utc, db=self._db_pool,
        )

    @activity.defn(name="write_forwarding_log_complete")
    async def write_forwarding_log_complete(self, forwarding_id, bank_id, terminal_decision, smb_workflow_id):
        from modules.cts.workflows.activities.smb_forwarding_activities import (
            write_forwarding_log_complete as _real,
        )
        return await _real(forwarding_id, bank_id, terminal_decision, smb_workflow_id, db=self._db_pool)

    @activity.defn(name="write_smb_forwarding_audit")
    async def write_smb_forwarding_audit(self, forwarding_id, bank_id, terminal_decision, completion_type):
        from modules.cts.workflows.activities.smb_forwarding_activities import (
            write_smb_forwarding_audit as _real,
        )
        return await _real(
            forwarding_id, bank_id, terminal_decision, completion_type,
            immudb_client=self._immudb_client,
        )

    # ------------------------------------------------------------------
    # Sub-Member Bank notifications / risk shield (sub_member_batch_ledgers)
    # ------------------------------------------------------------------

    @activity.defn(name="notify_sub_member_return")
    async def notify_sub_member_return(
        self, instrument_id, bank_id, sub_member_id, return_reason, bucket, amount_range, cheque_number_suffix,
    ):
        from modules.cts.sub_member.activities import notify_sub_member_return as _real
        return await _real(
            instrument_id, bank_id, sub_member_id, return_reason, bucket, amount_range,
            cheque_number_suffix, event_producer=self._event_producer,
        )

    @activity.defn(name="emit_batch_ledger_update")
    async def emit_batch_ledger_update(self, bank_id, sub_member_id, session_date, clearing_session, bucket):
        from modules.cts.sub_member.activities import emit_batch_ledger_update as _real
        return await _real(bank_id, sub_member_id, session_date, clearing_session, bucket, db=self._db_pool)

    @activity.defn(name="check_return_rate_shield")
    async def check_return_rate_shield(
        self, bank_id, sub_member_id, session_date, clearing_session, mock_shield_status=None,
    ):
        from modules.cts.sub_member.activities import check_return_rate_shield as _real
        return await _real(
            bank_id, sub_member_id, session_date, clearing_session,
            mock_shield_status=mock_shield_status,
            db=self._db_pool, event_producer=self._event_producer, immudb_client=self._immudb_client,
        )

    # ------------------------------------------------------------------
    # Feedback loop — corpus accumulation + retrain threshold + promote
    # These need minio_client + redis_client injected from self.
    # ------------------------------------------------------------------

    @activity.defn(name="accumulate_corpus_entry")
    async def accumulate_corpus_entry(
        self,
        signal_result: FeedbackSignalResult,
        image_path: str,
        ocr_text: str,
        corpus_type: str,
    ) -> None:
        return await _fa_accumulate_corpus_entry(
            signal_result, image_path, ocr_text, corpus_type,
            minio_client=self._minio_client,
            redis_client=self._redis_client,
        )

    @activity.defn(name="check_retrain_threshold")
    async def check_retrain_threshold(
        self,
        bank_id: str,
        corpus_type: str,
    ) -> RetrainThresholdResult:
        return await _fa_check_retrain_threshold(
            bank_id, corpus_type,
            minio_client=self._minio_client,
            redis_client=self._redis_client,
        )

    @activity.defn(name="promote_model")
    async def promote_model(
        self,
        bank_id: str,
        mlflow_run_id: str,
        corpus_type: str,
    ) -> None:
        return await _fa_promote_model(
            bank_id, mlflow_run_id, corpus_type,
            minio_client=self._minio_client,
            redis_client=self._redis_client,
            db_pool=self._db_pool,
        )

    @activity.defn(name="emit_payee_feedback_signal")
    async def emit_payee_feedback_signal(self, inp: PayeeFeedbackInput) -> FeedbackSignalResult:
        return await _fa_emit_payee_feedback_signal(inp, db_pool=self._db_pool)

    @activity.defn(name="emit_micr_feedback_signal")
    async def emit_micr_feedback_signal(self, inp: MicrFeedbackInput) -> FeedbackSignalResult:
        return await _fa_emit_micr_feedback_signal(inp, db_pool=self._db_pool)

    @activity.defn(name="dispatch_retrain_job")
    async def dispatch_retrain_job(self, bank_id: str, corpus_type: str) -> RetrainJobResult:
        return await _fa_dispatch_retrain_job(bank_id, corpus_type, db_pool=self._db_pool)

    @activity.defn(name="run_shadow_evaluation")
    async def run_shadow_evaluation(
        self, bank_id: str, mlflow_run_id: str, corpus_type: str
    ) -> ShadowEvalResult:
        return await _fa_run_shadow_evaluation(
            bank_id, mlflow_run_id, corpus_type, db_pool=self._db_pool
        )

    # ------------------------------------------------------------------
    # Decision persistence (cts.agent_decisions in YugabyteDB)
    # ------------------------------------------------------------------

    @activity.defn(name="persist_agent_decision")
    async def persist_agent_decision(self, inp: PersistDecisionInput):
        from modules.cts.workflows.activities.persist_decision import persist_agent_decision as _real
        if self._db_pool is None:
            return await _real(inp, db_conn=None)
        async with self._db_pool.acquire() as conn:
            return await _real(inp, db_conn=conn)

    @activity.defn(name="validate_cheque_series")
    async def validate_cheque_series(self, inp):
        from modules.cts.workflows.activities.cheque_series import (
            validate_cheque_series as _real, ChequeSeriesActivityInput,
        )
        if isinstance(inp, dict):
            inp = ChequeSeriesActivityInput(**inp)
        return await _real(inp, cbs_connector=self._cbs_connector,
                           cheque_leaf_vault=self._cheque_leaf_vault, config_service=self._config_service)

    @activity.defn(name="validate_ifsc")
    async def validate_ifsc(self, inp):
        from modules.cts.workflows.activities.ifsc_validator import validate_ifsc as _real, IFSCValidatorInput
        from modules.cts.ifsc.repository import IFSCRepository
        if isinstance(inp, dict):
            inp = IFSCValidatorInput(**inp)
        repo = IFSCRepository(self._db_pool) if self._db_pool is not None else None
        return await _real(inp, repo=repo)

    @activity.defn(name="persist_mismatch_hold_db")
    async def persist_mismatch_hold_db(self, inp: PersistMismatchHoldInput):
        from modules.cts.workflows.mismatch_resolution_workflow import persist_mismatch_hold_db as _real
        return await _real(inp, db_pool=self._db_pool)

    @activity.defn(name="resolve_mismatch_db")
    async def resolve_mismatch_db(self, inp: ResolveMismatchDbInput):
        from modules.cts.workflows.mismatch_resolution_workflow import resolve_mismatch_db as _real
        return await _real(inp, db_pool=self._db_pool)

    # ------------------------------------------------------------------
    # Cheque leaf lifecycle — DI-wired so Temporal's pydantic_data_converter
    # correctly deserialises MarkLeafPresentedInput (bare functions in
    # NO_DI_ACTIVITIES received inp as a raw dict because the second
    # cheque_leaf_vault parameter confused Temporal's arg-type inference).
    # ------------------------------------------------------------------

    @activity.defn(name="mark_leaf_presented")
    async def mark_leaf_presented(self, inp: MarkLeafPresentedInput) -> LeafLifecycleResult:
        return await _ll_mark_leaf_presented(inp, cheque_leaf_vault=self._cheque_leaf_vault)

    @activity.defn(name="mark_leaf_paid")
    async def mark_leaf_paid(self, inp: MarkLeafPaidInput) -> LeafLifecycleResult:
        return await _ll_mark_leaf_paid(inp, cheque_leaf_vault=self._cheque_leaf_vault)

    @activity.defn(name="mark_leaf_returned")
    async def mark_leaf_returned(self, inp: MarkLeafReturnedInput) -> LeafLifecycleResult:
        return await _ll_mark_leaf_returned(inp, cheque_leaf_vault=self._cheque_leaf_vault)

    # ------------------------------------------------------------------
    # NGCH file build + submission (previously NO_DI_ACTIVITIES)
    # ------------------------------------------------------------------

    @activity.defn(name="build_and_upload_ngch_files")
    async def build_and_upload_ngch_files(self, inp):
        from modules.cts.workflows.activities.ngch_lot_assembly_activity import (
            build_and_upload_ngch_files as _real,
        )
        return await _real(
            inp,
            db_pool=self._db_pool,
            minio_client=self._minio_client,
            hsm=self._hsm_signer,
            config_svc=self._config_service,
        )

    @activity.defn(name="build_ngch_file")
    async def build_ngch_file(self, inp):
        from modules.cts.workflows.activities.ngch_submission_activities import (
            build_ngch_file as _real,
        )
        return await _real(inp, lot_store=self._lot_store, hsm=self._hsm_signer)

    @activity.defn(name="submit_to_ngch")
    async def submit_to_ngch(self, inp):
        from modules.cts.workflows.activities.ngch_submission_activities import (
            submit_to_ngch as _real,
        )
        return await _real(inp, ngch_client=self._ngch_adapter)

    @activity.defn(name="confirm_acknowledgement")
    async def confirm_acknowledgement(self, inp):
        from modules.cts.workflows.activities.ngch_submission_activities import (
            confirm_acknowledgement as _real,
        )
        return await _real(inp, ngch_client=self._ngch_adapter)

    @activity.defn(name="fetch_ngch_settlement_report")
    async def fetch_ngch_settlement_report(self, inp):
        from modules.cts.workflows.activities.session_reconciliation_activities import (
            fetch_ngch_settlement_report as _real,
        )
        return await _real(inp, ngch_client=self._ngch_adapter)

    @activity.defn(name="notify_representation_pending")
    async def notify_representation_pending(self, inp):
        from modules.cts.workflows.activities.representation_activities import (
            notify_representation_pending as _real,
        )
        # No dispatcher is currently wired on this worker (see di_dependencies
        # docstring) — the activity degrades to notified=False, same as every
        # other unwired-dependency activity in this codebase, until a real
        # run needs a live WhatsApp/email notification for this event.
        return await _real(inp)

    @activity.defn(name="re_submit_to_ngch_for_representation")
    async def re_submit_to_ngch_for_representation(self, inp):
        from modules.cts.workflows.activities.representation_activities import (
            re_submit_to_ngch_for_representation as _real,
        )
        return await _real(inp, ngch_client=self._ngch_adapter)

    # ------------------------------------------------------------------
    # Inward batch ingestion (InwardBatchIngestionWorkflow)
    # ------------------------------------------------------------------

    @activity.defn(name="load_cheque_workflow_config")
    async def load_cheque_workflow_config(self, bank_id: str) -> dict:
        return await self._config_service.get_workflow_thresholds(bank_id)

    @activity.defn(name="parse_inward_batch")
    async def parse_inward_batch(self, inp: ParseInwardBatchInput):
        return await _parse_inward_batch(inp, minio_client=self._minio_client)

    @activity.defn(name="upload_instrument_images")
    async def upload_instrument_images(self, inp: UploadInstrumentImagesInput):
        return await _upload_instrument_images(inp, minio_client=self._minio_client)

    @activity.defn(name="insert_inward_instrument")
    async def insert_inward_instrument(self, inp: InsertInwardInstrumentInput):
        return await _insert_inward_instrument(
            inp, db_pool=self._db_pool, kafka_producer=self._event_producer,
            pepper=await _get_pii_pepper(self._config_service, inp.bank_id) or "",
        )

    # ------------------------------------------------------------------
    # Registration list — every bound method Worker() should dispatch to.
    # ------------------------------------------------------------------

    @property
    def redis_client(self):
        """Expose redis_client for use by co-process consumers (e.g. human_review_consumer)."""
        return self._redis_client

    @property
    def immudb_client(self):
        """Expose immudb_client for use by co-process consumers."""
        return self._immudb_client

    def di_dependencies(self) -> dict:
        """name -> live dependency, for bind_di_activity. Names an activity may ask for
        that this worker does not have (sb_connector, dispatcher, enroller ...) are
        simply absent -> the activity receives None and degrades as coded."""
        return {
            "db_pool": self._db_pool, "lot_store": self._lot_store,
            "event_producer": self._event_producer, "redis_client": self._redis_client,
            "orchestrator": self._orchestrator, "config_service": self._config_service,
            "cbs_connector": self._cbs_connector, "minio_client": self._minio_client,
            "account_vault": getattr(self, "_account_vault", None),
            "dispatcher": getattr(self, "_dispatcher", None),
            "alert_auditor": getattr(self, "_alert_auditor", None),
            "delivery_engine": getattr(self, "_delivery_engine", None),
            "routing_service": getattr(self, "_routing_service", None),
        }

    @property
    def db_pool(self):
        """Expose db_pool for co-process consumers (human_review_consumer status update)."""
        return self._db_pool

    def activity_list(self) -> list:
        """All 30 DI-needing activities as bound methods, ready for
        Worker(activities=...). The one remaining registered CTS activity
        (validate_cts2010) takes no injectable dependency and is registered
        directly from worker.py as a bare function — see NO_DI_ACTIVITIES
        there."""
        return [
            self.check_cbs_balance,
            self.check_account_status,
            self.record_drawee_name,
            self.check_sub_member_suspension,
            self.record_payee_name,
            self.classify_bucket,
            self.sip_hold_check,
            self.check_image_quality,
            self.load_signatures_from_cbs,
            self.load_pps_from_cbs,
            self.lookup_pps,
            self.detect_signatures,
            self.check_security_features,
            self.verify_signature,
            self.warm_redis_vault,
            self.verify_vault_integrity,
            self.check_stop_payment,
            self.fetch_delta_stop_payments,
            self.fetch_delta_canceled_leaves,
            self.update_bloom_filter,
            self.ocr_extract,
            self.detect_alteration,
            self.score_fraud,
            self.run_vision_presentment_check,
            self.synthesise_decision,
            self.write_audit,
            self.file_to_ngch,
            self.push_to_review_queue,
            self.publish_mismatch_hold,
            self.create_lot_entry,
            self.get_kill_switch_status,
            self.validate_smb_forwarding_window,
            self.write_forwarding_log_start,
            self.write_forwarding_log_complete,
            self.write_smb_forwarding_audit,
            self.notify_sub_member_return,
            self.emit_batch_ledger_update,
            self.check_return_rate_shield,
            # Feedback loop — DI-wired (all need db_pool for DB writes)
            self.accumulate_corpus_entry,
            self.check_retrain_threshold,
            self.promote_model,
            self.emit_payee_feedback_signal,
            self.emit_micr_feedback_signal,
            self.dispatch_retrain_job,
            self.run_shadow_evaluation,
            # Decision persistence (cts.agent_decisions)
            self.persist_agent_decision,
            self.persist_mismatch_hold_db,
            self.validate_cheque_series,
            self.validate_ifsc,
            self.resolve_mismatch_db,
            # Cheque leaf lifecycle (DI-wired — was bare function causing dict deserialization)
            self.mark_leaf_presented,
            self.mark_leaf_paid,
            self.mark_leaf_returned,
            # NGCH file build + submission (DI-wired)
            self.build_and_upload_ngch_files,
            self.build_ngch_file,
            self.submit_to_ngch,
            self.confirm_acknowledgement,
            self.fetch_ngch_settlement_report,
            self.notify_representation_pending,
            self.re_submit_to_ngch_for_representation,
            # Inward batch ingestion
            self.load_cheque_workflow_config,
            self.parse_inward_batch,
            self.upload_instrument_images,
            self.insert_inward_instrument,
        ]


# ---------------------------------------------------------------------------
# Construction — one real dependency at a time, independently fail-safe.
# ---------------------------------------------------------------------------

async def build_bound_activities(bank_id: str, config_service: Any) -> BoundCTSActivities:
    """
    Constructs every real dependency BoundCTSActivities needs, logging a
    WARNING and leaving that one dependency None on failure rather than
    aborting worker startup — consistent with this codebase's established
    graceful-degradation philosophy (CLAUDE.md NFR section): one bank's
    CBS/OPA/Redis/Kafka/vLLM being unreachable must never prevent the
    others from coming up, and every dependency here is already None-safe
    inside the activity it's injected into.
    """
    cbs_connector = await _build_cbs_connector(config_service, bank_id)
    redis_client = await _build_redis_client(config_service)
    immudb_client = await _build_immudb_client(config_service, bank_id)
    event_producer = await _build_event_producer(config_service, bank_id)
    db_pool = await _build_db_pool(config_service)
    ngch_adapter = await _build_ngch_adapter(config_service, bank_id, db_pool)
    opa_client = await _build_opa_client(config_service)
    orchestrator = await _build_cascade_orchestrator(config_service, bank_id)
    fraud_vllm_client = await _build_fraud_vllm_client(config_service)
    fraud_model, fraud_explainer = await _build_fraud_model(config_service)
    vision_vllm_client = await _build_vision_vllm_client(config_service)
    hsm_signer = _build_hsm_signer(config_service, bank_id)
    minio_client = await _build_minio_client(config_service)
    if minio_client is not None:
        from shared.storage.buckets import ensure_required_buckets
        await ensure_required_buckets(minio_client)

    pepper = await _get_pii_pepper(config_service, bank_id)
    # The embedder is built first: the vault must serve vectors made by THIS embedder (a different one's are never compared).
    embedding_model = await _build_embedding_model(config_service)
    signature_vault = _build_signature_vault(bank_id, pepper, redis_client, db_pool,
                                             embedder_version=getattr(embedding_model, "version_id", None))
    pps_vault = _build_pps_vault(bank_id, pepper, redis_client, db_pool)
    account_vault = _build_account_vault(bank_id, pepper, redis_client, db_pool)
    bloom_client = await _build_bloom_client(redis_client, bank_id, config_service)
    cheque_leaf_vault = _build_cheque_leaf_vault(bank_id, pepper, db_pool, bloom_client, redis_client)

    lot_store = await _build_lot_store(db_pool, minio_client, config_service)
    from shared.notifications.factory import build_dispatcher
    dispatcher = await build_dispatcher(config_service, bank_id, db_pool=db_pool)   # email/WhatsApp when configured, the bell whenever there is a database
    from shared.alerting.factory import build_alert_auditor
    alert_auditor = await build_alert_auditor(config_service, bank_id, redis=redis_client, immudb_writer=immudb_client)
    from shared.alerting.factory import build_delivery_engine
    delivery_engine = await build_delivery_engine(config_service, bank_id, db_pool=db_pool, dispatcher=dispatcher, auditor=alert_auditor)
    from shared.alerting.factory import build_routing_service
    routing_service = build_routing_service(config_service, bank_id, db_pool) if db_pool is not None else None

    return BoundCTSActivities(
        bank_id=bank_id,
        cbs_connector=cbs_connector,
        redis_client=redis_client,
        immudb_client=immudb_client,
        event_producer=event_producer,
        ngch_adapter=ngch_adapter,
        opa_client=opa_client,
        signature_vault=signature_vault,
        account_vault=account_vault,
        embedding_model=embedding_model,
        pps_vault=pps_vault,
        bloom_client=bloom_client,
        orchestrator=orchestrator,
        fraud_vllm_client=fraud_vllm_client,
        fraud_model=fraud_model,
        fraud_explainer=fraud_explainer,
        vision_vllm_client=vision_vllm_client,
        config_service=config_service,
        db_pool=db_pool,
        hsm_signer=hsm_signer,
        minio_client=minio_client,
        cheque_leaf_vault=cheque_leaf_vault,
        lot_store=lot_store,
        dispatcher=dispatcher,
        alert_auditor=alert_auditor,
        delivery_engine=delivery_engine,
        routing_service=routing_service,
    )


async def _build_lot_store(db_pool: Any, minio_client: Any, config_service: Any) -> Any:
    """Constructs LotStore with the already-built db_pool and minio_client."""
    try:
        from modules.cts.lot.lot_store import LotStore
        bucket = "astra-cts"
        try:
            bucket = config_service.get_platform("minio.cts_bucket")
        except Exception:
            pass
        if db_pool is None or minio_client is None:
            log.warning(
                "worker_activities.lot_store_unavailable",
                db_pool_ok=db_pool is not None,
                minio_ok=minio_client is not None,
            )
            return None
        # LotStore speaks the raw synchronous minio.Minio API (get_object/put_object); the worker's
        # MinioObjectStore is an async wrapper around it (found live: no attribute 'get_object').
        raw_client = getattr(minio_client, "_client", minio_client)
        store = LotStore(db_pool=db_pool, minio_client=raw_client, bucket=bucket)
        log.info("worker_activities.lot_store_ready", bucket=bucket)
        return store
    except Exception as exc:
        log.warning("worker_activities.lot_store_build_failed", error=str(exc))
        return None


async def _build_db_pool(config_service: Any) -> Any:
    """asyncpg pool for cts schema tables (sub_member_banks, smb_forwarding_log,
    sub_member_batch_ledgers) — same DSN key and pool sizing convention as
    apps/api/main.py's db_pool_cts and modules/cts/crl/service.py's CRLService."""
    try:
        import asyncpg
        dsn = await config_service.get_secret("db.cts.dsn")
        from shared.db.codecs import register_lenient_codecs
        pool = await asyncpg.create_pool(dsn=dsn, min_size=2, max_size=10, command_timeout=30,
                                         init=register_lenient_codecs)
        log.info("worker_activities.db_pool_ready")
        return pool
    except Exception as exc:
        log.warning("worker_activities.db_pool_unavailable", error=str(exc))
        return None


async def _build_cbs_connector(config_service: Any, bank_id: str) -> Any:
    from shared.cbs_connector.finacle import FinacleCBSConnector
    from shared.cbs_connector.bancs import BaNCSCBSConnector
    from shared.cbs_connector.flexcube import FlexCubeCBSConnector
    from shared.cbs_connector.dev_stub import DevStubCBSConnector

    _CONNECTOR_CLASSES = {
        "finacle": FinacleCBSConnector,
        "bancs": BaNCSCBSConnector,
        "flexcube": FlexCubeCBSConnector,
        "dev_stub": DevStubCBSConnector,   # dev/test only — refuses outside ASTRA_ENV=development
    }
    try:
        connector_type = config_service.get_platform("cbs.connector.type")
        base_url = config_service.get_platform("cbs.base_url")
        cls = _CONNECTOR_CLASSES.get(connector_type.lower())
        if cls is None:
            log.warning("worker_activities.cbs_connector_unknown_type", connector_type=connector_type)
            return None
        pepper = await _get_pii_pepper(config_service, bank_id)
        connector = cls(base_url=base_url, bank_id=bank_id, pepper=pepper)
        connector.connect()  # sync — all three CBS connectors expose a sync connect()
        log.info("worker_activities.cbs_connector_ready", connector_type=connector_type)
        return connector
    except Exception as exc:
        log.warning("worker_activities.cbs_connector_unavailable", bank_id=bank_id, error=str(exc))
        return None


async def _build_redis_client(config_service: Any) -> Any:
    try:
        import redis.asyncio as aioredis
        redis_url = await config_service.get_secret("redis.cts.url")
        from shared.config.redis_options import redis_options
        client = aioredis.from_url(redis_url, decode_responses=False, **redis_options(config_service.get_platform))
        await client.ping()
        log.info("worker_activities.redis_client_ready")
        return client
    except Exception as exc:
        log.warning("worker_activities.redis_client_unavailable", error=str(exc))
        return None


async def _build_immudb_client(config_service: Any, bank_id: str) -> Any:
    try:
        from shared.audit.immudb_client import ImmudbClient
        from shared.audit.immudb_writer import AsyncImmudbWriter
        host = config_service.get_platform("immudb.host")
        port = int(config_service.get_platform("immudb.port"))
        username = await config_service.get_secret("immudb.username")
        password = await config_service.get_secret("immudb.password")
        client = ImmudbClient()
        client.connect(host=host, port=port, bank_id=bank_id, username=username, password=password)  # sync — immudb-py is sync
        log.info("worker_activities.immudb_client_ready")
        # write_audit.py (and every other caller) expects an async
        # .write(collection=, event_type=, bank_id=, ...) — the raw client
        # only has a sync write_event() with collection fixed at connect
        # time. Wrap it so the interface every activity already calls
        # actually exists.
        return AsyncImmudbWriter(client)
    except Exception as exc:
        log.warning("worker_activities.immudb_client_unavailable", bank_id=bank_id, error=str(exc))
        return None


async def _build_event_producer(config_service: Any, bank_id: str) -> Any:
    try:
        from shared.event_bus.producer import EventProducer
        bootstrap_servers = await config_service.get_secret("kafka.bootstrap_servers")
        producer = EventProducer(bootstrap_servers=bootstrap_servers, bank_id=bank_id, module="cts")
        producer.connect()  # sync — kafka-python is sync
        log.info("worker_activities.event_producer_ready")
        return producer
    except Exception as exc:
        log.warning("worker_activities.event_producer_unavailable", bank_id=bank_id, error=str(exc))
        return None


async def _build_ngch_adapter(config_service: Any, bank_id: str, db_pool: Any = None) -> Any:
    try:
        from modules.cts.mcp.ngch_adapter import NGCHAdapter
        from shared.config.config_service import ConfigKeyNotFoundError
        try:
            dev_stub = config_service.get_platform("ngch.dev_stub").lower() == "true"
        except ConfigKeyNotFoundError:
            dev_stub = False
        if dev_stub:   # dev/test stand-in — refuses to connect outside ASTRA_ENV=development
            from modules.cts.mcp.dev_stub_ngch import DevStubNGCHAdapter
            stub = DevStubNGCHAdapter(bank_id=bank_id, db_pool=db_pool)
            stub.connect()
            log.warning("worker_activities.ngch_dev_stub_active", bank_id=bank_id)
            return stub
        base_url = config_service.get_platform("ngch.rest_base_url")
        adapter = NGCHAdapter(bank_id=bank_id, base_url=base_url)
        await adapter.connect(config_service=config_service)
        log.info("worker_activities.ngch_adapter_ready")
        return adapter
    except Exception as exc:
        log.warning("worker_activities.ngch_adapter_unavailable", bank_id=bank_id, error=str(exc))
        return None


async def _build_opa_client(config_service: Any) -> Any:
    """Layer 4 business policy. Default: in-process PolicyEngine (rules are Layer 3
    config — no extra container, CLAUDE.md §2.6). An external OPA is used only when a
    bank explicitly sets the opa.url platform value."""
    try:
        from shared.config.config_service import ConfigKeyNotFoundError
        try:
            opa_url = config_service.get_platform("opa.url")
        except ConfigKeyNotFoundError:
            from shared.policy_engine import PolicyEngine
            log.info("worker_activities.policy_engine_ready")
            return PolicyEngine(config_service)
        import httpx
        from shared.opa_client import OPAClient
        client = OPAClient(opa_url=opa_url, http_client=httpx.AsyncClient(timeout=2.0))
        log.info("worker_activities.opa_client_ready")
        return client
    except Exception as exc:
        log.warning("worker_activities.opa_client_unavailable", error=str(exc))
        return None


async def _build_cascade_orchestrator(config_service: Any, bank_id: str) -> Any:
    """One CascadeOrchestrator serves ocr_extract, detect_alteration, and
    run_vision_presentment_check — l1/l2 are generic vLLM-compatible
    clients; which model/queue is used is selected per-call inside the
    orchestrator (see shared/ai/model_cascade.py)."""
    try:
        from openai import AsyncOpenAI
        from shared.ai.model_cascade import CascadeOrchestrator

        l1_base_url = config_service.get_platform("vllm.l1_url")
        l2_base_url = config_service.get_platform("vllm.l2_url")
        l1_client = AsyncOpenAI(base_url=l1_base_url, api_key="astra-internal")
        l2_client = AsyncOpenAI(base_url=l2_base_url, api_key="astra-internal")
        ai_config = await config_service.get_ai_config(bank_id)
        orchestrator = CascadeOrchestrator(
            l1_client=l1_client, l2_client=l2_client, config=ai_config, bank_id=bank_id,
        )
        log.info("worker_activities.cascade_orchestrator_ready")
        return orchestrator
    except Exception as exc:
        log.warning("worker_activities.cascade_orchestrator_unavailable", bank_id=bank_id, error=str(exc))
        return None


async def _build_fraud_model(config_service: Any):
    """(model, explainer) from cts.fraud_model_path, or (None, None) -> rule-based fallback."""
    try:
        path = await config_service.get("cts.fraud_model_path")
    except Exception:
        return None, None
    from modules.cts.fraud_model import load_fraud_model
    model, explainer = load_fraud_model(path if isinstance(path, str) else None)
    if model is not None:
        log.warning("worker_activities.fraud_model_loaded", source=model.source, synthetic=model.synthetic)
    return model, explainer


async def _build_fraud_vllm_client(config_service: Any) -> Any:
    """score_fraud's vllm_client is only used for a post-hoc natural-
    language rationale (Llama 3.3 70B, cts-reasoning queue) — separate
    from the L1/L2 vision/OCR cascade and from the XGBoost score itself.

    apps/ai-server/ was a hyphenated directory on disk with a broken,
    Windows-incompatible git symlink at apps/ai_server (see git history:
    "chore: track apps/ai_server symlink for Python import compatibility")
    — someone already hit this and worked around it with a symlink that
    doesn't survive checkout on filesystems/configs without symlink
    support, silently falling back to a placeholder text file instead.
    Fixed for real: apps/ai_server is now the one real underscored
    directory (git mv, no symlink), with cicd.md's lint path and Docker
    build context updated to match. headroom_client.py's own
    `from headroom import compress` was also a hard top-level import with
    no fallback — headroom-ai[ml] needs a Rust toolchain to build and
    isn't installed here; wrapped in try/except with a passthrough
    fallback, matching the class's own already-established
    degrade-on-compression-failure behaviour.
    """
    try:
        from apps.ai_server.headroom_client import HeadroomVLLMClient
        base_url = await config_service.get("vllm.url")
        client = HeadroomVLLMClient(base_url=base_url)
        log.info("worker_activities.fraud_vllm_client_ready")
        return client
    except Exception as exc:
        log.warning("worker_activities.fraud_vllm_client_unavailable", error=str(exc))
        return None


async def _build_vision_vllm_client(config_service: Any) -> Any:
    """detect_signatures uses this client for the cts-vision-l1 queue
    (Qwen2-VL 7B — fast L1 pass).  Same HeadroomVLLMClient as the fraud
    client; the queue is specified per-call in extra_body, not here."""
    try:
        # OpenAI-compatible client: the vision activities call
        # .chat.completions.create(extra_body={"queue": ...}) per ai-inference rules.
        from openai import AsyncOpenAI
        base_url = await config_service.get("vllm.url")
        client = AsyncOpenAI(base_url=f"{base_url.rstrip('/')}/v1", api_key="x-istio", max_retries=0)
        log.info("worker_activities.vision_vllm_client_ready")
        return client
    except Exception as exc:
        log.warning("worker_activities.vision_vllm_client_unavailable", error=str(exc))
        return None


async def _get_name_cipher(config_service: Any) -> Any:
    """Cipher for stored names. None when unavailable: the caller then stores nothing."""
    try:
        from shared.crypto.factory import get_cipher
        return await get_cipher(config_service)
    except Exception as exc:
        log.warning("worker_activities.cipher_unavailable", error=str(exc))
        return None


async def _get_pii_pepper(config_service: Any, bank_id: str) -> str:
    try:
        return await config_service.get_secret("pii_hash_pepper")
    except Exception as exc:
        log.warning("worker_activities.pii_pepper_unavailable", bank_id=bank_id, error=str(exc))
        return ""


def _build_signature_vault(bank_id: str, pepper: str, redis_client: Any, db_pool: Any = None, embedder_version: Any = None) -> Any:
    if not pepper:
        log.warning("worker_activities.signature_vault_skipped_no_pepper", bank_id=bank_id)
        return None
    try:
        from modules.cts.vaults.signature_vault import SignatureVault
        vault = SignatureVault(bank_id=bank_id, pepper=pepper, db_pool=db_pool, embedder_version=embedder_version)
        vault.connect(redis_client=redis_client)  # sync
        log.info("worker_activities.signature_vault_ready", embedder_version=embedder_version)
        return vault
    except Exception as exc:
        log.warning("worker_activities.signature_vault_unavailable", bank_id=bank_id, error=str(exc))
        return None


def _build_account_vault(bank_id: str, pepper: str, redis_client: Any, db_pool: Any = None) -> Any:
    if not pepper:
        log.warning("worker_activities.account_vault_skipped_no_pepper", bank_id=bank_id)
        return None
    try:
        from modules.cts.vaults.account_vault import AccountVault
        vault = AccountVault(bank_id=bank_id, pepper=pepper, db_pool=db_pool)
        vault.connect(redis_client=redis_client)  # sync
        log.info("worker_activities.account_vault_ready")
        return vault
    except Exception as exc:
        log.warning("worker_activities.account_vault_unavailable", bank_id=bank_id, error=str(exc))
        return None


def _build_pps_vault(bank_id: str, pepper: str, redis_client: Any, db_pool: Any = None) -> Any:
    if not pepper:
        log.warning("worker_activities.pps_vault_skipped_no_pepper", bank_id=bank_id)
        return None
    try:
        from modules.cts.vaults.pps_vault import PPSVault
        vault = PPSVault(bank_id=bank_id, pepper=pepper, db_pool=db_pool)
        vault.connect(redis_client=redis_client)  # sync
        log.info("worker_activities.pps_vault_ready")
        return vault
    except Exception as exc:
        log.warning("worker_activities.pps_vault_unavailable", bank_id=bank_id, error=str(exc))
        return None


def _build_cheque_leaf_vault(
    bank_id: str, pepper: str, db_pool: Any, bloom_client: Any, redis_client: Any
) -> Any:
    if not pepper:
        log.warning("worker_activities.cheque_leaf_vault_skipped_no_pepper", bank_id=bank_id)
        return None
    try:
        from modules.cts.vaults.cheque_leaf_vault import ChequeLeafVault
        vault = ChequeLeafVault(
            bank_id=bank_id, pepper=pepper,
            db_pool=db_pool, bloom_filter=bloom_client,
        )
        vault.connect(redis_client=redis_client)
        log.info("worker_activities.cheque_leaf_vault_ready", bank_id=bank_id)
        return vault
    except Exception as exc:
        log.warning("worker_activities.cheque_leaf_vault_unavailable", bank_id=bank_id, error=str(exc))
        return None


def _build_hsm_signer(config_service: Any, bank_id: str) -> Any:
    """
    Construct VaultTransitSigner for HSM-signing audit events before Immudb write.

    Uses Vault Transit engine so the signing key never leaves Vault — satisfying
    CLAUDE.md §11 "no software-held private keys". In production, Vault's backend
    is a FIPS 140-2 Level 3 HSM.

    Key name read from config_service (hsm.transit_key_name) so banks can use
    their own Vault Transit key without a code change. VAULT_ADDR and VAULT_TOKEN
    are the only two env vars allowed in application code (secrets-vault.md §IV) —
    they are injected by the Vault agent sidecar at pod startup.
    """
    try:
        from shared.hsm.vault_transit_signer import VaultTransitSigner
        key_name = config_service.get_platform("hsm.transit_key_name")
        signer = VaultTransitSigner.from_env(key_name=key_name)
        log.info("worker_activities.hsm_signer_ready", bank_id=bank_id, key_name=key_name)
        return signer
    except Exception as exc:
        log.warning("worker_activities.hsm_signer_unavailable", bank_id=bank_id, error=str(exc))
        import os
        if os.environ.get("ASTRA_ENV", "").lower() == "development":
            from shared.hsm.dev_stub_hsm import DevStubHSMSigner
            log.warning("worker_activities.hsm_dev_stub_active", bank_id=bank_id)
            return DevStubHSMSigner()
        return None


async def _build_bloom_client(redis_client: Any, bank_id: str, config_service: Any) -> Any:
    try:
        from modules.cts.vaults.canceled_leaf_bloom import CanceledLeafBloom
        try:
            expected_items = await config_service.get("vault.bloom_expected_items")
        except Exception:
            expected_items = 100_000  # CanceledLeafBloom's own Layer 1 default
        try:
            false_positive_rate = await config_service.get("vault.bloom_false_positive_rate")
        except Exception:
            false_positive_rate = 0.001  # CanceledLeafBloom's own Layer 1 default
        client = CanceledLeafBloom(
            redis_client=redis_client,
            bank_id=bank_id,
            expected_items=expected_items,
            false_positive_rate=false_positive_rate,
        )
        await client.initialize()  # idempotent — BF.RESERVE with the configured capacity/fpr
        log.info("worker_activities.bloom_client_ready")
        return client
    except Exception as exc:
        log.warning("worker_activities.bloom_client_unavailable", bank_id=bank_id, error=str(exc))
        return None


def _platform_or_none(config_service: Any, key: str) -> Any:
    try:
        return config_service.get_platform(key) or None
    except Exception:
        return None


async def _build_minio_client(config_service: Any) -> Any:
    """MinIO client for corpus accumulation (OCR feedback loop)."""
    try:
        from shared.storage.minio_client import MinioObjectStore
        endpoint = await config_service.get_secret("minio.endpoint")
        access_key = await config_service.get_secret("minio.access_key")
        secret_key = await config_service.get_secret("minio.secret_key")
        from shared.config.exceptions import ConfigKeyNotFoundError
        try:   # same platform flag the API reads; secure by default when unset
            secure = str(config_service.get_platform("minio.secure")).lower() in ("true", "1")
        except ConfigKeyNotFoundError:
            secure = True
        client = MinioObjectStore(
            endpoint=endpoint,
            access_key=access_key,
            secret_key=secret_key,
            secure=secure,
            kms_key_id=_platform_or_none(config_service, "minio.kms_key_id"),
        )
        log.info("worker_activities.minio_client_ready", secure=secure)
        from shared.storage.image_fetch import configure_default_store
        configure_default_store(client)        # s3:// image URLs resolve through this store
        return client
    except Exception as exc:
        log.warning("worker_activities.minio_client_unavailable", error=str(exc))
        return None


async def _build_embedding_model(config_service: Any = None) -> Any:
    """Signature embedder. signature.embedder_checkpoint names an on-prem trained checkpoint (modules/cts/signature_training); when it is
    unset or cannot be loaded this falls back to the generic backbone (see its module docstring), which stays flagged untrained so an
    automatic confirm is never supported by it. Either way `trained` is what the verifier reads, and a trained checkpoint only sets it
    once its model card records a promotion."""
    import asyncio

    checkpoint = ""
    if config_service is not None:
        try:
            checkpoint = (await config_service.get("signature.embedder_checkpoint")) or ""
        except Exception as exc:
            log.warning("worker_activities.embedder_checkpoint_config_unavailable", error=str(exc))
    if checkpoint:
        try:
            from modules.cts.signature_training.embedder import TrainedSignatureEmbedder
            model = await asyncio.to_thread(TrainedSignatureEmbedder, checkpoint)
            log.info("worker_activities.embedding_model_ready", model=model.MODEL_LABEL, trained=model.trained)
            return model
        except Exception as exc:
            log.warning("worker_activities.embedder_checkpoint_unusable_using_generic", checkpoint=checkpoint, error=str(exc))
    try:
        from shared.ai.local_signature_embedder import LocalSignatureEmbedder
        model = await asyncio.to_thread(LocalSignatureEmbedder)
        log.info("worker_activities.embedding_model_ready", model="resnet18-imagenet-generic")
        return model
    except Exception as exc:
        log.warning("worker_activities.embedding_model_unavailable", error=str(exc))
        return None


def bind_di_activity(fn: Any, deps: dict) -> Any:
    """Turn a bare activity `fn(inp, dep1=None, dep2=None, ...)` into a single-`inp`
    activity with `deps` injected. Needed because Temporal drops parameter type hints
    when an activity has more parameters than payloads, so the bare function received
    a plain dict and no dependencies."""
    import inspect
    import typing
    from pydantic import BaseModel
    from temporalio import activity as _activity

    params = list(inspect.signature(fn).parameters.values())
    extras = [p.name for p in params[1:]]
    hints = typing.get_type_hints(fn)
    model = hints.get(params[0].name)

    async def _wrapper(inp):
        if isinstance(inp, dict) and isinstance(model, type) and issubclass(model, BaseModel):
            inp = model.model_validate(inp)
        return await fn(inp, **{name: deps.get(name) for name in extras})

    _wrapper.__name__ = fn.__name__
    _wrapper.__qualname__ = fn.__name__
    _wrapper.__annotations__ = {"inp": model, "return": hints.get("return")} if model else {}
    return _activity.defn(name=fn.__name__)(_wrapper)


def split_di_activities(bare: list, deps: dict) -> tuple[list, list]:
    """(bound wrappers for activities that take extra params, untouched single-param ones)."""
    import inspect
    bound, plain = [], []
    for fn in bare:
        if len(inspect.signature(fn).parameters) > 1:
            bound.append(bind_di_activity(fn, deps))
        else:
            plain.append(fn)
    return bound, plain
