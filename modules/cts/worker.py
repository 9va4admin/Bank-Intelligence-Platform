"""
CTS Temporal Worker — polls cts-processing-{bank_id} task queue exclusively.

Registers all CTS workflows and activities.
Graceful shutdown: 2-minute drain window so in-flight workflows complete.
Never polls EJ task queues — module blast isolation enforced here.

Usage:
    python -m modules.cts.worker --bank-id saraswat-coop
"""
import asyncio
import os
import signal
import sys
from datetime import timedelta
from typing import Optional

import structlog

from shared.config.config_service import ConfigService
from shared.config.exceptions import ConfigKeyNotFoundError
from shared.observability.otel_setup import configure_otel
from shared.temporal.converter import pydantic_data_converter

log = structlog.get_logger()

# ---------------------------------------------------------------------------
# Retry policies — canonical constants from temporal.md
# ---------------------------------------------------------------------------

try:
    from temporalio.common import RetryPolicy
    from temporalio.client import Client
    from temporalio.worker import Worker, UnsandboxedWorkflowRunner
    from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions

    AI_ACTIVITY_RETRY = RetryPolicy(
        maximum_attempts=2,
        initial_interval=timedelta(seconds=1),
        backoff_coefficient=2.0,
        non_retryable_error_types=["ValidationError", "IETBreachError"],
    )

    NGCH_FILING_RETRY = RetryPolicy(
        maximum_attempts=3,
        initial_interval=timedelta(seconds=2),
        backoff_coefficient=2.0,
        maximum_interval=timedelta(seconds=30),
        non_retryable_error_types=["DuplicateFilingError"],
    )

    CBS_RETRY = RetryPolicy(
        maximum_attempts=3,
        initial_interval=timedelta(seconds=2),
        backoff_coefficient=1.5,
    )

    AUDIT_RETRY = RetryPolicy(
        maximum_attempts=0,      # 0 = unlimited in the Temporal Python SDK (None is invalid)
        initial_interval=timedelta(seconds=1),
        maximum_interval=timedelta(minutes=5),
    )

    _TEMPORAL_AVAILABLE = True

except ImportError:
    _TEMPORAL_AVAILABLE = False


# ---------------------------------------------------------------------------
# Workflow and activity imports
# ---------------------------------------------------------------------------

from modules.cts.queue_tier import humanreview_task_queue_for_tier
from modules.cts.workflows.cheque_workflow import ChequeProcessingWorkflow
from modules.cts.workflows.iet_watchdog_workflow import IETWatchdogWorkflow
from modules.cts.workflows.human_review_workflow import HumanReviewWorkflow
from modules.cts.workflows.vault_sync_workflow import VaultSyncWorkflow
from modules.cts.workflows.delta_vault_sync_workflow import DeltaVaultSyncWorkflow
from modules.cts.workflows.smb_forwarding_workflow import SMBForwardingWorkflow
from modules.cts.workflows.smb_cheque_processing_workflow import SMBChequeProcessingWorkflow
from modules.cts.workflows.outward_scan_workflow import OutwardScanWorkflow
from modules.cts.workflows.inward_batch_workflow import InwardBatchIngestionWorkflow
from modules.cts.workflows.mismatch_resolution_workflow import MismatchResolutionWorkflow
from modules.cts.workflows.batch_endorsement_workflow import BatchEndorsementWorkflow
from modules.cts.workflows.ngch_submission_workflow import NGCHSubmissionWorkflow
from modules.cts.workflows.clearing_session_workflow import ClearingSessionWorkflow
from modules.cts.workflows.session_reconciliation_workflow import SessionReconciliationWorkflow
from modules.cts.workflows.representation_workflow import ChequeRepresentationWorkflow
from modules.cts.workflows.sb_inward_forwarding_workflow import SBInwardForwardingWorkflow
from modules.cts.workflows.smb_vault_push_workflow import SMBVaultPushWorkflow
from modules.cts.workflows.agency_cc_workflow import AgencyCCWorkflow
from modules.cts.workflows.postdated_hold_workflow import PostDatedHoldWorkflow

from modules.cts.workflows.activities.ocr import ocr_extract
from modules.cts.workflows.activities.alteration import detect_alteration
from modules.cts.workflows.activities.signature import verify_signature
from modules.cts.workflows.activities.pps import lookup_pps
from modules.cts.workflows.activities.cbs import check_cbs_balance, check_account_status
from modules.cts.workflows.activities.drawee_name import record_drawee_name, record_payee_name
from modules.cts.workflows.activities.sub_member_suspension import check_sub_member_suspension
from modules.cts.workflows.activities.image_quality import check_image_quality
from modules.cts.workflows.activities.stop_payment import check_stop_payment
from modules.cts.workflows.activities.fraud import score_fraud
from modules.cts.workflows.activities.decision import synthesise_decision
from modules.cts.workflows.activities.ngch_filer import file_to_ngch
from modules.cts.workflows.activities.write_audit import write_audit
from modules.cts.workflows.activities.kill_switch_lookup import get_kill_switch_status
from modules.cts.workflows.activities.smb_forwarding_activities import (
    validate_smb_forwarding_window,
    write_forwarding_log_start,
    write_forwarding_log_complete,
    write_smb_forwarding_audit,
)
from modules.cts.workflows.vault_sync_workflow import (
    load_signatures_from_cbs,
    load_pps_from_cbs,
    warm_redis_vault,
    verify_vault_integrity,
)
from modules.cts.workflows.delta_vault_sync_workflow import (
    fetch_delta_stop_payments,
    fetch_delta_canceled_leaves,
    update_bloom_filter,
)
from modules.cts.workflows.human_review_workflow import push_to_review_queue
from modules.cts.sub_member.activities import (
    notify_sub_member_return,
    emit_batch_ledger_update,
    check_return_rate_shield,
)
from modules.cts.workflows.activities.outward_scan_activities import (
    validate_cts2010,
    create_lot_entry,
    run_vision_presentment_check,
    vision_extract_and_check,
    record_outward_scan_event,
    check_cheque_dedup,
    extract_rear_payee_details,
    validate_payee_account,
)
from modules.cts.workflows.activities.outward_payee_check import check_outward_payee
from modules.cts.workflows.activities.persist_outward_instrument import persist_outward_instrument, record_outward_held
from modules.cts.workflows.activities.postdated_hold_activities import (
    store_postdated_hold,
    mark_hold_cancelled,
)
from modules.cts.workflows.activities.security_features import check_security_features
from modules.cts.workflows.activities.review_queue_activities import close_unreviewed_item, open_review_item
from modules.cts.workflows.activities.ngch_metadata_cross_check import cross_check_ngch_metadata
from modules.cts.workflows.mismatch_resolution_workflow import (
    publish_mismatch_hold,
    persist_mismatch_hold_db,
    resolve_mismatch_db,
)
from modules.cts.workflows.activities.batch_endorsement_activities import (
    stamp_endorsement,
    update_lot_status,
)
from modules.cts.workflows.activities.ngch_submission_activities import (
    build_ngch_file,
    submit_to_ngch,
    confirm_acknowledgement,
)
from modules.cts.workflows.activities.clearing_session_activities import (
    seal_all_lots,
    update_session_status,
    mark_lots_submitted,
)
from modules.cts.workflows.activities.session_reconciliation_activities import (
    fetch_ngch_settlement_report,
    match_submitted_vs_settled,
    generate_rrf,
    mark_session_reconciled,
    record_outward_returns,
)
from modules.cts.workflows.activities.representation_activities import load_representation_window
from modules.cts.workflows.activities.sb_relay_activities import (
    resolve_crl_batch,
    publish_to_pu_queues,
    build_lot_package,
    sb_submit_lot,
    publish_relay_event,
)
from modules.cts.workflows.activities.smb_vault_push_activities import (
    parse_and_validate_smb_push,
    update_smb_vault,
)
from modules.cts.workflows.activities.platform_health_activities import (
    check_iet_risk_for_alert,
    check_human_review_for_alert,
    check_scanner_fleet_for_alert,
    check_vault_redis_coverage_for_alert,
    dispatch_platform_alert,
    probe_components,
    process_alert_outbox,
    record_alert_incident,
    run_alert_retention,
    sweep_stuck_workflows,
)
from modules.cts.workflows.alert_escalation_workflow import AlertEscalationWorkflow
from modules.cts.workflows.activities.alert_escalation_activities import plan_escalation, run_escalation_step
from modules.cts.workflows.platform_health_check_workflow import PlatformHealthCheckWorkflow, PlatformHealthInput
from modules.cts.worker_activities import build_bound_activities
from modules.cts.workflows.hold_escalation_workflow import HoldEscalationWorkflow
from modules.cts.workflows.feedback_workflow import (
    FeedbackAccumulatorWorkflow,
    ModelRetrainWorkflow,
    FeedbackEmitWorkflow,
)
from modules.cts.workflows.activities.hold_escalation import (
    send_hold_reminder,
    send_hold_critical_alert,
    send_hold_p0_alert,
)
from modules.cts.workflows.vault_file_drop_workflow import (
    VaultFileDropWorkflow,
    fetch_drop_file,
    process_vault_csv,
    archive_drop_file,
)
from shared.messages import get_message

# MSV (Multi-Signature Validation) — workflow + activities registered here
# alongside CTS so a single worker pod handles both. MSV uses its own task
# queue prefix ("msv-processing-{bank_id}") to isolate MSV capacity from CTS
# inward volume. Activities are registered via BoundMSVActivities built in
# build_bound_activities (see worker_activities.py).
try:
    from modules.msv.workflows.msv_workflow import MSVValidationWorkflow
    from modules.msv.workflows.activities.orchestrate import orchestrate_msv_validation
    from modules.msv.workflows.activities.cbs_sync import sync_signatories_from_cbs
    _MSV_AVAILABLE = True
except ImportError as _msv_import_err:
    log.warning("worker.msv_import_failed", error=str(_msv_import_err))
    _MSV_AVAILABLE = False

ALL_WORKFLOWS = [
    ChequeProcessingWorkflow,
    IETWatchdogWorkflow,
    HumanReviewWorkflow,
    VaultSyncWorkflow,
    DeltaVaultSyncWorkflow,
    SMBForwardingWorkflow,
    SMBChequeProcessingWorkflow,
    OutwardScanWorkflow,
    MismatchResolutionWorkflow,
    BatchEndorsementWorkflow,
    NGCHSubmissionWorkflow,
    ClearingSessionWorkflow,
    SessionReconciliationWorkflow,
    ChequeRepresentationWorkflow,
    SBInwardForwardingWorkflow,
    SMBVaultPushWorkflow,
    AgencyCCWorkflow,
    PlatformHealthCheckWorkflow,
    AlertEscalationWorkflow,
    HoldEscalationWorkflow,
    PostDatedHoldWorkflow,
    # OCR feedback loop
    FeedbackAccumulatorWorkflow,
    ModelRetrainWorkflow,
    FeedbackEmitWorkflow,
    # Vault file-drop (MinIO event → SFTP channel upload for all vault types)
    VaultFileDropWorkflow,
    # Inward batch ingestion (NGCH delivers PXF + CXF + CIBF → parse → DB → fan-out)
    InwardBatchIngestionWorkflow,
]

# Add MSV workflow when available
if _MSV_AVAILABLE:
    ALL_WORKFLOWS.append(MSVValidationWorkflow)

# Every registered CTS activity name, for reference/introspection. This list
# is NOT what gets passed to Worker() — see run_worker(), which combines
# NO_DI_ACTIVITIES (below, bare functions) with a BoundCTSActivities
# instance's DI-wired bound methods (modules/cts/worker_activities.py) built
# fresh per run_worker() call, since real dependency construction is async
# and needs a resolved bank_id + config_service that don't exist at import
# time.
ALL_ACTIVITIES = [
    ocr_extract,
    detect_alteration,
    verify_signature,
    lookup_pps,
    check_cbs_balance,
    check_account_status,
    record_drawee_name,
    record_payee_name,
    check_sub_member_suspension,
    check_image_quality,
    check_stop_payment,
    score_fraud,
    synthesise_decision,
    file_to_ngch,
    write_audit,
    get_kill_switch_status,
    validate_smb_forwarding_window,
    write_forwarding_log_start,
    write_forwarding_log_complete,
    write_smb_forwarding_audit,
    load_signatures_from_cbs,
    load_pps_from_cbs,
    warm_redis_vault,
    verify_vault_integrity,
    fetch_delta_stop_payments,
    fetch_delta_canceled_leaves,
    update_bloom_filter,
    push_to_review_queue,
    notify_sub_member_return,
    emit_batch_ledger_update,
    check_return_rate_shield,
    validate_cts2010,
    create_lot_entry,
    run_vision_presentment_check,
    check_security_features,
    publish_mismatch_hold,
    persist_mismatch_hold_db,
    resolve_mismatch_db,
    stamp_endorsement,
    update_lot_status,
    build_ngch_file,
    submit_to_ngch,
    confirm_acknowledgement,
    seal_all_lots,
    update_session_status,
    mark_lots_submitted,
    fetch_ngch_settlement_report,
    match_submitted_vs_settled,
    generate_rrf,
    mark_session_reconciled,
    record_outward_returns,
    load_representation_window,
    resolve_crl_batch,
    publish_to_pu_queues,
    build_lot_package,
    sb_submit_lot,
    publish_relay_event,
    parse_and_validate_smb_push,
    update_smb_vault,
    fetch_drop_file,
    process_vault_csv,
    archive_drop_file,
    check_iet_risk_for_alert,
    check_human_review_for_alert,
    check_scanner_fleet_for_alert,
    check_vault_redis_coverage_for_alert,
    dispatch_platform_alert,
    probe_components,
    process_alert_outbox,
    record_alert_incident,
    run_alert_retention,
    sweep_stuck_workflows,
    send_hold_reminder,
    send_hold_critical_alert,
    send_hold_p0_alert,
]

# Activities registered directly as bare functions.  Includes:
#   a) Pure computation (validate_cts2010 — no I/O)
#   b) Batch endorsement activities (stamp_endorsement, update_lot_status)
#   c) New stub activities for ClearingSession, SessionReconciliation,
#      SBRelay, SMBVaultPush, and AgencyCC workflows.
# NOTE: build_ngch_file, submit_to_ngch, confirm_acknowledgement, and
#   fetch_ngch_settlement_report have been moved to BoundCTSActivities
#   (DI-wired with lot_store + ngch_adapter). Removed from this list.
NO_DI_ACTIVITIES = [
    validate_cts2010,
    cross_check_ngch_metadata,
    # Batch endorsement (BatchEndorsementWorkflow)
    stamp_endorsement,
    update_lot_status,
    # Clearing session (ClearingSessionWorkflow)
    seal_all_lots,
    update_session_status,
    mark_lots_submitted,
    # Session reconciliation (SessionReconciliationWorkflow)
    match_submitted_vs_settled,
    generate_rrf,
    mark_session_reconciled,
    record_outward_returns,
    load_representation_window,
    # SB relay — inward forwarding + agency CC
    resolve_crl_batch,
    publish_to_pu_queues,
    build_lot_package,
    sb_submit_lot,
    publish_relay_event,
    # SMB vault push (SMBVaultPushWorkflow)
    parse_and_validate_smb_push,
    update_smb_vault,
    # check_security_features is a BoundCTSActivities method (needs vllm client + config)
    open_review_item,   # durable human-review queue (db_pool injected by the generic DI binder)
    close_unreviewed_item,
    # Platform health check alert engine (PlatformHealthCheckWorkflow)
    check_iet_risk_for_alert,
    check_human_review_for_alert,
    check_scanner_fleet_for_alert,
    check_vault_redis_coverage_for_alert,
    dispatch_platform_alert,
    probe_components,       # infrastructure probes (config_service injected by the generic DI binder)
    process_alert_outbox,   # retries due alert deliveries (delivery_engine, config_service injected)
    plan_escalation,        # alert escalation: when each step fires (db_pool, config_service injected)
    run_escalation_step,    # alert escalation: notify one step (delivery_engine, alert_auditor, db_pool injected)
    run_alert_retention,    # prunes old alert history (db_pool, config_service injected)
    record_alert_incident,  # opens/updates/resolves the incident an alert belongs to (db_pool, alert_auditor injected)
    sweep_stuck_workflows,  # auto-terminates CTS workflows exceeding max_age_minutes
    # Scan event recorder (OutwardScanWorkflow — branch monitor feed)
    record_outward_scan_event,
    persist_outward_instrument,
    record_outward_held,
    # Hold escalation (HoldEscalationWorkflow) — notification-only, no NGCH touch
    send_hold_reminder,
    send_hold_critical_alert,
    send_hold_p0_alert,
    # Outward scanning — dedup, rear OCR, payee account validation, CR-120 vision
    vision_extract_and_check,
    check_cheque_dedup,
    extract_rear_payee_details,
    validate_payee_account,
    # Outward payee name check (deposit slip / kiosk / cheque reverse)
    check_outward_payee,
    # Post-dated hold persistence (PostDatedHoldWorkflow)
    store_postdated_hold,
    mark_hold_cancelled,
    # Vault file-drop (VaultFileDropWorkflow — MinIO event → VaultUploadProcessor)
    fetch_drop_file,
    process_vault_csv,
    archive_drop_file,
    # OCR feedback loop — accumulate/threshold/promote/emit/dispatch/shadow are
    # all in BoundCTSActivities (db_pool injection required)
]

# MSV activities — added when MSV package is available
if _MSV_AVAILABLE:
    NO_DI_ACTIVITIES.extend([
        orchestrate_msv_validation,
        sync_signatories_from_cbs,
        # Note: MSVValidationWorkflow also calls write_audit — the CTS write_audit
        # activity registered above (shared name "write_audit") serves both workflows.
    ])


# ---------------------------------------------------------------------------
# Worker startup
# ---------------------------------------------------------------------------

def _registered_activities(bound_activities) -> list:
    """Every activity the Worker registers: bare single-`inp` ones as-is, bare ones that
    need dependencies wrapped by bind_di_activity (Temporal drops type hints and passes
    a dict when an activity has extra params), plus the class-bound DI activities."""
    from modules.cts.worker_activities import split_di_activities
    wrapped, plain = split_di_activities(list(NO_DI_ACTIVITIES), bound_activities.di_dependencies())
    return plain + wrapped + bound_activities.activity_list()


def _maybe_apply_load_test_stubs(bound_activities, config_service):
    """DEV ONLY: swap the six AI activities for instant stubs when the
    cts.load_test_ai_stubs platform flag is "true". Refused outside development."""
    try:
        enabled = str(config_service.get_platform("cts.load_test_ai_stubs")).lower() == "true"
    except ConfigKeyNotFoundError:
        enabled = False
    if not enabled:
        return bound_activities
    from modules.cts.dev.load_test_activities import apply_load_test_stubs
    log.warning("worker.load_test_ai_stubs_active", note="AI activities are STUBS — pipeline load test only")
    return apply_load_test_stubs(bound_activities)



async def _start_platform_health(client, bank_id: str) -> None:
    """Start the per-bank health monitor (a singleton, id cts-platform-health-{bank_id}). Already running is the normal case after a restart."""
    from shared.messages import get_message
    get_message("CTS_IET_BREACH_RISK_CHEQUES_WITHIN", near_breach_count=0)    # warm the registry (~6 s) before any workflow step needs it:
    #                                                                            a cold load inside a workflow trips the SDK's deadlock detector
    try:
        from temporalio.common import WorkflowIDReusePolicy
        from temporalio.exceptions import WorkflowAlreadyStartedError
        await client.start_workflow(
            PlatformHealthCheckWorkflow.run,
            PlatformHealthInput(bank_id=bank_id),
            id=f"cts-platform-health-{bank_id}",
            task_queue=f"cts-processing-{bank_id}",
            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
        )
        log.info("worker.platform_health_started", bank_id=bank_id)
    except Exception as exc:
        if type(exc).__name__ == "WorkflowAlreadyStartedError":
            log.info("worker.platform_health_already_running", bank_id=bank_id)
            try:      # ask it to roll over so it runs the code this worker has (a monitor started before an upgrade keeps its old path otherwise)
                await client.get_workflow_handle(f"cts-platform-health-{bank_id}").signal(PlatformHealthCheckWorkflow.request_restart)
            except Exception as signal_exc:
                log.warning("worker.platform_health_restart_signal_failed", bank_id=bank_id, error=str(signal_exc))
        else:
            log.warning("worker.platform_health_start_failed", bank_id=bank_id, error=str(exc))     # never stop the worker over the monitor

async def run_worker(bank_id: str, config_service: Optional[ConfigService] = None) -> None:
    if not _TEMPORAL_AVAILABLE:
        log.error("worker.temporal_not_installed", bank_id=bank_id)
        raise RuntimeError(
            get_message("CTS_TEMPORALIO_PACKAGE_NOT_INSTALLED_RUN")
        )

    if config_service is None:
        config_service = ConfigService()
        await config_service.initialise()

    # temporal.address and temporal.namespace are Layer 2 (Helm-injected
    # deployment topology) — synchronous get_platform(), no DB round-trip.
    try:
        temporal_address = config_service.get_platform("temporal.address")
    except ConfigKeyNotFoundError:
        temporal_address = "localhost:7233"
        log.warning("worker.temporal_address_not_configured", fallback=temporal_address)

    try:
        temporal_namespace = config_service.get_platform("temporal.namespace")
    except ConfigKeyNotFoundError:
        temporal_namespace = "default"

    try:
        platform_version = config_service.get_platform("platform.version")
    except ConfigKeyNotFoundError:
        platform_version = "dev"

    task_queue = f"cts-processing-{bank_id}"

    configure_otel(
        service_name="cts-agent-worker",
        service_version=platform_version,
        bank_id=bank_id,
    )

    log.info(
        "worker.starting",
        bank_id=bank_id,
        task_queue=task_queue,
        temporal_address=temporal_address,
    )

    # Real dependency construction (CBS/Redis/Immudb/Kafka/NGCH/OPA/vLLM) is
    # async and per-bank — cannot happen at module import time. Each
    # dependency degrades independently to None on failure; see
    # modules/cts/worker_activities.py's module docstring.
    bound_activities = await build_bound_activities(bank_id, config_service)
    bound_activities = _maybe_apply_load_test_stubs(bound_activities, config_service)
    worker_activities = _registered_activities(bound_activities)

    client = await Client.connect(
        temporal_address,
        namespace=temporal_namespace,
        data_converter=pydantic_data_converter,
    )

    # UnsandboxedWorkflowRunner disables Temporal's determinism sandbox.
    # Acceptable in dev/POC — the sandbox exists to catch non-deterministic
    # workflow code during development. In production Helm values this will
    # be replaced with a SandboxedWorkflowRunner once pydantic v2 + datetime
    # sandbox interop is resolved upstream.
    _sandbox_runner = UnsandboxedWorkflowRunner()

    # Processing worker — handles ChequeProcessingWorkflow + all other CTS workflows
    processing_worker = Worker(
        client,
        task_queue=task_queue,
        workflows=ALL_WORKFLOWS,
        activities=worker_activities,
        workflow_runner=_sandbox_runner,
        max_concurrent_workflow_tasks=100,
        max_concurrent_activities=200,
        graceful_shutdown_timeout=timedelta(minutes=2),
    )

    # Per-tier human review workers — HumanReviewWorkflow is started on the tier-
    # specific task queue by ChequeProcessingWorkflow so that high-value reviews
    # never compete for worker capacity with standard-value volume.
    hr_standard_worker = Worker(
        client,
        task_queue=humanreview_task_queue_for_tier(bank_id, "standard"),
        workflows=[HumanReviewWorkflow],
        activities=worker_activities,
        workflow_runner=_sandbox_runner,
        max_concurrent_workflow_tasks=50,
        max_concurrent_activities=50,
        graceful_shutdown_timeout=timedelta(minutes=2),
    )
    hr_highvalue_worker = Worker(
        client,
        task_queue=humanreview_task_queue_for_tier(bank_id, "high_value"),
        workflows=[HumanReviewWorkflow],
        activities=worker_activities,
        workflow_runner=_sandbox_runner,
        max_concurrent_workflow_tasks=20,
        max_concurrent_activities=20,
        graceful_shutdown_timeout=timedelta(minutes=2),
    )
    hr_veryhigh_worker = Worker(
        client,
        task_queue=humanreview_task_queue_for_tier(bank_id, "very_high"),
        workflows=[HumanReviewWorkflow],
        activities=worker_activities,
        workflow_runner=_sandbox_runner,
        max_concurrent_workflow_tasks=10,
        max_concurrent_activities=10,
        graceful_shutdown_timeout=timedelta(minutes=2),
    )

    shutdown_event = asyncio.Event()

    def _handle_signal(*_):
        log.info("worker.shutdown_requested", bank_id=bank_id)
        shutdown_event.set()

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _handle_signal)
        except NotImplementedError:
            # ProactorEventLoop (Windows) never implements add_signal_handler —
            # production runs on Linux K8s pods where the loop-native path
            # above always succeeds; this fallback only serves local Windows
            # dev/test runs so graceful shutdown still works there too.
            signal.signal(sig, lambda *_: _handle_signal())

    # OutwardScanTrigger bridges cts.outward.scanned.{bank_id} Kafka topic to
    # OutwardScanWorkflow. Gracefully skipped when Kafka is not yet configured.
    trigger = None
    try:
        kafka_bootstrap = config_service.get_platform("kafka.bootstrap_servers")
        from modules.cts.scanner.outward_scan_trigger import OutwardScanTrigger
        trigger = OutwardScanTrigger(
            bank_id=bank_id,
            bootstrap_servers=kafka_bootstrap,
            temporal_client=client,
            task_queue=task_queue,
        )
    except ConfigKeyNotFoundError:
        log.warning(
            "worker.outward_scan_trigger_skipped",
            bank_id=bank_id,
            reason="kafka.bootstrap_servers not configured",
        )
    except ImportError:
        log.warning(
            "worker.outward_scan_trigger_skipped",
            bank_id=bank_id,
            reason="OutwardScanTrigger module unavailable",
        )

    # DropFolderWatcher — monitors per-branch drop folders for OEM scanner output,
    # maps files to ScannedChequeInput, and publishes BatchScannedEvents to Kafka.
    # One WatcherConfig per branch entry in cts.scanner.watcher_configs (list of dicts).
    # Each entry must carry: branch_id, pu_id, drop_folder, metadata_glob,
    # stability_wait_seconds, scanner_config_id (looked up in scanner_configs table).
    # ScannerDropFolderMapper requires a ScannerConfig (loaded from DB/config_service).
    # ScannerFactory (adapters.py) resolves the hardware adapter per branch.
    # Gracefully skipped when not configured or Kafka unavailable.
    drop_watcher_tasks: list[asyncio.Task] = []
    drop_watchers: list = []
    try:
        from pathlib import Path
        from modules.cts.scanner.file_watcher import DropFolderWatcher, WatcherConfig
        from modules.cts.scanner.mapper import ScannerDropFolderMapper, ScannerConfig
        from modules.cts.scanner.adapters import ScannerFactory  # noqa: F401 — imported for wiring

        kafka_bootstrap_for_watcher = config_service.get_platform("kafka.bootstrap_servers")
        try:
            watcher_cfgs = await config_service.get(f"cts.scanner.watcher_configs.{bank_id}")
        except Exception:
            watcher_cfgs = None   # not configured for this bank — watcher simply not started
        if watcher_cfgs:
            from shared.event_bus.producer import EventProducer as _KafkaProducer
            for branch_cfg in watcher_cfgs:
                branch_id = branch_cfg.get("branch_id", "")
                pu_id = branch_cfg.get("pu_id", "")
                drop_folder = Path(branch_cfg.get("drop_folder", f"/data/cts/scanner/{bank_id}/{branch_id}"))
                metadata_glob = branch_cfg.get("metadata_glob", "*.dat")
                stability_secs = int(branch_cfg.get("stability_wait_seconds", 2))
                kafka_topic = f"cts.outward.scanned.{bank_id}"
                scanner_config_dict = branch_cfg.get("scanner_config", {})

                try:
                    scanner_config = ScannerConfig(**{
                        "scanner_config_id": scanner_config_dict.get("scanner_config_id", f"{bank_id}-{branch_id}"),
                        "bank_id": bank_id,
                        "branch_id": branch_id,
                        "scanner_oem": scanner_config_dict.get("scanner_oem", "generic"),
                        "scanner_model": scanner_config_dict.get("scanner_model", "generic"),
                        "output_format": scanner_config_dict.get("output_format", "csv"),
                        "date_format": scanner_config_dict.get("date_format", "%d%m%Y"),
                        "amount_format": scanner_config_dict.get("amount_format", "DECIMAL_DOT"),
                        "field_mapping": scanner_config_dict.get("field_mapping", {}),
                        "image_naming_pattern": scanner_config_dict.get("image_naming_pattern", "{scan_id}"),
                        "image_side_mapping": scanner_config_dict.get("image_side_mapping", {}),
                        "drop_folder_path": str(drop_folder),
                    })
                    mapper = ScannerDropFolderMapper(scanner_config)
                    watcher_kafka = _KafkaProducer(bootstrap_servers=kafka_bootstrap_for_watcher, module="cts")
                    cfg = WatcherConfig(
                        bank_id=bank_id,
                        branch_id=branch_id,
                        pu_id=pu_id,
                        drop_folder=drop_folder,
                        metadata_glob=metadata_glob,
                        stability_wait_seconds=stability_secs,
                        kafka_topic=kafka_topic,
                    )
                    watcher = DropFolderWatcher(config=cfg, mapper=mapper, kafka_producer=watcher_kafka)
                    drop_watchers.append(watcher)
                    log.info("worker.drop_folder_watcher_configured", bank_id=bank_id, branch_id=branch_id, drop_folder=str(drop_folder))
                except Exception as _branch_exc:
                    log.warning("worker.drop_folder_watcher_branch_failed", bank_id=bank_id, branch_id=branch_id, error=str(_branch_exc))
        else:
            log.info("worker.drop_folder_watcher_skipped", bank_id=bank_id, reason="no watcher configs under cts.scanner.watcher_configs")
    except ConfigKeyNotFoundError:
        log.info("worker.drop_folder_watcher_skipped", bank_id=bank_id, reason="kafka.bootstrap_servers not configured")
    except Exception as exc:
        log.warning("worker.drop_folder_watcher_init_failed", bank_id=bank_id, error=str(exc))

    async def _run_watcher_loop(watcher: "DropFolderWatcher") -> None:
        """Poll drop folder for new files every 2 seconds."""
        import asyncio as _asyncio
        from pathlib import Path as _Path
        cfg = watcher._cfg
        while not shutdown_event.is_set():
            try:
                for path in cfg.drop_folder.glob(cfg.metadata_glob):
                    if not watcher.should_skip(path):
                        prior = path.stat().st_size if path.exists() else -1
                        await _asyncio.sleep(cfg.stability_wait_seconds)
                        from modules.cts.scanner.file_watcher import is_file_stable
                        if is_file_stable(path, prior_size=prior):
                            await watcher.process_file(path)
            except Exception as _exc:
                log.warning("worker.drop_folder_poll_error", bank_id=bank_id, error=str(_exc))
            await _asyncio.sleep(2)

    # Human review consumer — reads cts.human.review.{bank_id} Kafka topic.
    # In AUTO/HYBRID allocation_mode: auto-assigns or schedules deferred assign
    # immediately when an instrument enters the human review queue.
    # Gracefully skipped when Kafka is not configured (dev/test environments).
    consumer_task = None
    try:
        kafka_bootstrap = config_service.get_platform("kafka.bootstrap_servers")
        from modules.cts.consumers.human_review_consumer import run_consumer as _run_hr_consumer
        consumer_task = asyncio.create_task(
            _run_hr_consumer(
                bank_id=bank_id,
                bootstrap_servers=kafka_bootstrap,
                immudb=bound_activities.immudb_client,
                db=bound_activities.db_pool,
                redis=bound_activities.redis_client,
                config_svc=config_service,
            )
        )
        log.info("worker.human_review_consumer_started", bank_id=bank_id)
    except ConfigKeyNotFoundError:
        log.warning(
            "worker.human_review_consumer_skipped",
            bank_id=bank_id,
            reason="kafka.bootstrap_servers not configured",
        )
    except ImportError:
        log.warning(
            "worker.human_review_consumer_skipped",
            bank_id=bank_id,
            reason="human_review_consumer module unavailable",
        )

    trigger_task = None
    # Run the 4 workers as independent tasks rather than a single combined
    # `async with A, B, C, D:` — found live (2026-09-23) that the combined form
    # left Temporal reporting ZERO pollers for any of the 4 task queues even
    # though this coroutine logged worker.ready and sat in its idle loop
    # believing it was serving. `Worker.__aenter__` only schedules `run()` as a
    # background task against `asyncio.current_task()`; with 4 workers sharing
    # one current task, a fatal error surfacing from any single worker's run()
    # cancels that shared task, and can leave the others' polling loops never
    # actually scheduled. Running each worker.run() as its own task, with a
    # plain worker.shutdown() on exit, makes the 4 workers genuinely
    # independent — confirmed live: an isolated single-worker repro using this
    # exact construction registered WORKFLOW/ACTIVITY pollers immediately,
    # where the combined form registered none.
    _all_workers = [processing_worker, hr_standard_worker, hr_highvalue_worker, hr_veryhigh_worker]
    _worker_names = ["processing", "hr_standard", "hr_highvalue", "hr_veryhigh"]

    def _make_done_cb(_name):
        def _cb(_task):
            if _task.cancelled():
                log.warning("worker.run_task_cancelled", worker=_name)
                return
            _exc = _task.exception()
            if _exc is not None:
                log.error("worker.run_task_failed", worker=_name, error=repr(_exc))
        return _cb

    _worker_run_tasks = []
    for _name, _w in zip(_worker_names, _all_workers):
        _t = asyncio.create_task(_w.run())
        _t.add_done_callback(_make_done_cb(_name))
        _worker_run_tasks.append(_t)
    await _start_platform_health(client, bank_id)
    try:
        if trigger is not None:
            trigger_task = asyncio.create_task(trigger.run())
            log.info("worker.outward_scan_trigger_started", bank_id=bank_id)

        for _watcher in drop_watchers:
            _task = asyncio.create_task(_run_watcher_loop(_watcher))
            drop_watcher_tasks.append(_task)
        if drop_watcher_tasks:
            log.info("worker.drop_folder_watchers_started", bank_id=bank_id, count=len(drop_watcher_tasks))

        log.info(
            "worker.ready",
            bank_id=bank_id,
            task_queue=task_queue,
            hr_queues=[
                humanreview_task_queue_for_tier(bank_id, t)
                for t in ("standard", "high_value", "very_high")
            ],
        )
        # asyncio.Event.wait() can be cancelled by Temporal's Rust-bridge task
        # dispatch on Windows SelectorEventLoop when live workflows are present.
        # Poll in short sleeps instead — functionally equivalent, avoids the issue.
        while not shutdown_event.is_set():
            await asyncio.sleep(0.5)

        if trigger is not None:
            trigger.stop()
        if trigger_task is not None:
            try:
                await asyncio.wait_for(trigger_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        for _task in drop_watcher_tasks:
            _task.cancel()
        if drop_watcher_tasks:
            await asyncio.gather(*drop_watcher_tasks, return_exceptions=True)

        if consumer_task is not None:
            consumer_task.cancel()
            try:
                await asyncio.wait_for(consumer_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
    finally:
        await asyncio.gather(*(w.shutdown() for w in _all_workers), return_exceptions=True)
        await asyncio.gather(*_worker_run_tasks, return_exceptions=True)

    log.info("worker.stopped", bank_id=bank_id)


def main() -> None:
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=get_message("CTS_ASTRA_CTS_TEMPORAL_WORKER"))
    parser.add_argument("--bank-id", required=True, help=get_message("CTS_BANK_IDENTIFIER_E_G_SARASWAT"))
    args = parser.parse_args()

    # Temporal's Rust core (temporalio.bridge) requires SelectorEventLoop on Windows.
    # ProactorEventLoop (Windows default) breaks the long-polling gRPC calls so the
    # worker connects but never actually polls any task queue.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    asyncio.run(run_worker(bank_id=args.bank_id))


if __name__ == "__main__":
    main()
