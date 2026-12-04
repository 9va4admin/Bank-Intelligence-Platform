"""
Human review consumer — reads cts.human.review.{bank_id}.

On every CTS_HUMAN_REVIEW_REQUIRED event:
  1. Writes CTS_REVIEW_ASSIGNED audit record to Immudb (RBI-auditable event)
  2. Updates cts.cheque_instruments status to IN_HUMAN_REVIEW in YugabyteDB
     so the ops UI can display the work queue and assign to a reviewer.
  3. Triggers allocation based on allocation_mode (Layer 3 config):
       AUTO   — immediately auto-assigns to a reviewer from the active pool
       HYBRID — schedules deferred auto-assign after hybrid_auto_assign_timeout_minutes
       SELF   — no auto-assign; reviewer self-claims from the queue

IET deadline is captured in the audit record so reviewers know urgency.
"""
import time as _time

import structlog

from shared.event_bus.schemas import KafkaEventEnvelope

from modules.cts.review_queue import open_item

log = structlog.get_logger()

_HANDLED_EVENT_TYPES = {"CTS_HUMAN_REVIEW_REQUIRED"}

_UPDATE_STATUS_SQL = """
UPDATE cts.cheque_instruments
   SET status            = 'IN_HUMAN_REVIEW',
       review_assigned_at = NOW()
 WHERE instrument_id = $1
   AND bank_id       = $2
   AND filed_at IS NULL
"""


async def handle_human_review_event(
    envelope: KafkaEventEnvelope,
    immudb=None,
    db=None,
    redis=None,
    config_svc=None,
    consumer_bank_id: str = "",
) -> None:
    """
    Handler registered with EventConsumer for cts.human.review.{bank_id}.

    All failures are caught and logged — consumer never crashes on a bad message.
    redis and config_svc are optional; when absent, allocation steps are skipped
    and the instrument stays unclaimed (SELF mode fallback).
    """
    if consumer_bank_id and envelope.bank_id != consumer_bank_id:
        return

    if envelope.event_type not in _HANDLED_EVENT_TYPES:
        log.debug(
            "human_review_consumer.skipped_unknown_event_type",
            event_type=envelope.event_type,
            bank_id=envelope.bank_id,
        )
        return

    payload = envelope.payload
    instrument_id = payload.get("instrument_id", "")
    workflow_id = payload.get("workflow_id", "")
    iet_deadline = payload.get("iet_deadline")
    context_bundle = payload.get("context_bundle", {})

    # 1. Immudb audit write — every routing to human review is RBI-auditable
    if immudb is not None:
        try:
            await immudb.write(
                collection=f"cts_{envelope.bank_id}",
                event_type="CTS_REVIEW_ASSIGNED",
                bank_id=envelope.bank_id,
                instrument_id=instrument_id,
                payload={
                    "instrument_id": instrument_id,
                    "workflow_id": workflow_id,
                    "iet_deadline": iet_deadline,
                    "context_bundle": context_bundle,
                },
            )
        except Exception as exc:
            log.error(
                "human_review_consumer.immudb_write_failed",
                instrument_id=instrument_id,
                bank_id=envelope.bank_id,
                error=str(exc),
            )
    else:
        log.warning(
            "human_review_consumer.immudb_unavailable",
            instrument_id=instrument_id,
            bank_id=envelope.bank_id,
        )

    # 2. YugabyteDB — move instrument to IN_HUMAN_REVIEW so ops UI shows it
    if db is not None:
        try:
            async with db.acquire() as conn:
                await conn.execute(
                    _UPDATE_STATUS_SQL,
                    instrument_id,
                    envelope.bank_id,
                )
                await _open_durable_item(conn, envelope.bank_id, instrument_id, workflow_id,
                                         iet_deadline, payload, context_bundle)
        except Exception as exc:
            log.error(
                "human_review_consumer.db_update_failed",
                instrument_id=instrument_id,
                bank_id=envelope.bank_id,
                error=str(exc),
            )
    else:
        log.warning(
            "human_review_consumer.db_unavailable",
            instrument_id=instrument_id,
            bank_id=envelope.bank_id,
        )

    # 3. Allocation — AUTO fires immediately; HYBRID schedules deferred; SELF no-ops
    if redis is None:
        log.warning(
            "human_review_consumer.redis_unavailable_skipping_allocation",
            instrument_id=instrument_id,
            bank_id=envelope.bank_id,
        )
        return

    cts_config: dict = {}
    if config_svc is not None:
        try:
            cts_config = await config_svc.get_cts_config(envelope.bank_id)
        except Exception as exc:
            log.warning(
                "human_review_consumer.config_fetch_failed",
                instrument_id=instrument_id,
                bank_id=envelope.bank_id,
                error=str(exc),
            )

    allocation_mode = cts_config.get("allocation_mode", "SELF")

    from modules.cts.allocation.lock_service import LockService
    from modules.cts.allocation.allocation_service import AllocationService

    lock_svc = LockService(redis_client=redis)
    pu_id = payload.get("pu_id") or (context_bundle or {}).get("pu_id")
    is_validation = payload.get("stage") == "VALIDATION"
    maker_id = payload.get("maker_id")
    try:
        if is_validation:
            # Maker-checker: the maker has decided. The item moves to the Validation (VAL) queue, remembering where it came
            # from and who made the decision (so they can never check it); the maker no longer holds it.
            prev = await lock_svc.get_item_meta(envelope.bank_id, instrument_id)
            await lock_svc.update_item_meta(
                envelope.bank_id, instrument_id, bucket="VAL",
                origin_bucket=prev.get("origin_bucket") or prev.get("bucket"),
                maker_id=maker_id, maker_decision=payload.get("maker_decision"), stage="VALIDATION",
                queued_at=_time.time(),
                **({"pu_id": pu_id} if pu_id else {}),
            )
            await lock_svc.force_release(instrument_id, bank_id=envelope.bank_id)
            if db is not None:
                try:
                    from modules.cts.review_queue import escalate
                    async with db.acquire() as conn:
                        # the review item is keyed by the review workflow, not the cheque workflow in the message
                        await escalate(conn, bank_id=envelope.bank_id,
                                       workflow_id=f"cts-humanreview-{envelope.bank_id}-{instrument_id}",
                                       actor=maker_id or "maker", reason="MAKER_DECIDED")
                except Exception as exc:  # noqa: BLE001 - the durable record is best-effort here
                    log.warning("human_review_consumer.escalate_failed", instrument_id=instrument_id, error=str(exc))
        else:
            await lock_svc.set_item_meta(
                envelope.bank_id, instrument_id, pu_id=pu_id,
                iet_deadline=float(iet_deadline) if iet_deadline else None,
                bucket=payload.get("bucket") or "HR",          # an event that carries no bucket is general human review
                queued_at=_time.time(),
            )
            if payload.get("system_decision"):
                await lock_svc.update_item_meta(envelope.bank_id, instrument_id, system_decision=payload["system_decision"])
    except Exception as exc:
        log.warning("human_review_consumer.item_meta_failed", instrument_id=instrument_id, error=str(exc))

    if allocation_mode == "SELF":
        log.debug(
            "human_review_consumer.allocation_self_mode_no_op",
            instrument_id=instrument_id,
            bank_id=envelope.bank_id,
        )
        return

    from modules.cts.allocation.subscriptions import SubscriptionStore
    alloc_svc = AllocationService(lock_service=lock_svc, subscriptions=SubscriptionStore(db, redis=redis))
    retry_seconds = int(cts_config.get("allocation_retry_seconds", 60))

    if allocation_mode == "AUTO":
        # Immediately auto-assign from the active reviewer pool
        try:
            available = await lock_svc.get_active_reviewers(envelope.bank_id)
            result = await alloc_svc.auto_assign(instrument_id, available, cts_config, bank_id=envelope.bank_id,
                                                 exclude={maker_id} if maker_id else None)
            if result.claimed:
                log.info(
                    "human_review_consumer.auto_assigned",
                    instrument_id=instrument_id,
                    reviewer_id=result.reviewer_id,
                    bank_id=envelope.bank_id,
                )
            else:
                log.warning(
                    "human_review_consumer.auto_assign_failed_no_active_reviewers",
                    instrument_id=instrument_id,
                    bank_id=envelope.bank_id,
                    active_reviewer_count=len(available),
                    reason=getattr(result, "reason", None),
                )
                # Nobody is free right now (not logged in, at the cap, or out of their processing unit): try again shortly. The
                # retry is picked up by the next queue poll (pop_due_hybrid_pending), so the item is never dropped.
                if getattr(result, "reason", None) not in ("MISC_SELF_CLAIM", "SELF_MODE"):
                    await lock_svc.add_hybrid_pending(envelope.bank_id, instrument_id, _time.time() + retry_seconds)
        except Exception as exc:
            log.error(
                "human_review_consumer.auto_assign_error",
                instrument_id=instrument_id,
                bank_id=envelope.bank_id,
                error=str(exc),
            )

    elif allocation_mode == "HYBRID":
        # Schedule deferred auto-assign — fires after hybrid_auto_assign_timeout_minutes
        # if no reviewer has self-claimed by then. pop_due_hybrid_pending() is called
        # on each queue poll in cts_inward.py.
        timeout_minutes = int(cts_config.get("hybrid_auto_assign_timeout_minutes", 5))
        now = _time.time()
        assign_after_ts = now + timeout_minutes * 60
        if iet_deadline:
            # An item nobody picks up before its IET is deemed approved: never wait past the urgent margin.
            urgent_from = float(iet_deadline) - float(cts_config.get("allocation_urgent_margin_minutes", 0)) * 60
            assign_after_ts = max(now, min(assign_after_ts, urgent_from))
        try:
            await lock_svc.add_hybrid_pending(envelope.bank_id, instrument_id, assign_after_ts)
            log.info(
                "human_review_consumer.hybrid_pending_scheduled",
                instrument_id=instrument_id,
                bank_id=envelope.bank_id,
                assign_after_ts=assign_after_ts,
                timeout_minutes=timeout_minutes,
            )
        except Exception as exc:
            log.error(
                "human_review_consumer.hybrid_pending_schedule_error",
                instrument_id=instrument_id,
                bank_id=envelope.bank_id,
                error=str(exc),
            )


async def _open_durable_item(conn, bank_id, instrument_id, workflow_id, iet_deadline, payload, context_bundle):
    """Record the item in cts.human_review_items (INWARD, level 1). Never raises: the Redis/Kafka queue
    remains the fast path; this is the durable record."""
    from datetime import datetime, timedelta, timezone
    try:
        now = datetime.now(timezone.utc)
        iet_dt = datetime.fromtimestamp(float(iet_deadline), tz=timezone.utc) if iet_deadline else None
        await open_item(
            conn, bank_id=bank_id, direction="INWARD", instrument_id=instrument_id,
            workflow_id=f"cts-humanreview-{bank_id}-{instrument_id}",
            parent_workflow_id=workflow_id or f"cts-{bank_id}-{instrument_id}",
            escalation_reason=str(payload.get("reason") or payload.get("escalation_reason") or "HUMAN_REVIEW_REQUIRED"),
            context_bundle=context_bundle or {},
            review_deadline_at=iet_dt or (now + timedelta(minutes=55)),
            iet_deadline_at=iet_dt,
            queue_tier=str(payload.get("queue_tier") or "standard"),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("human_review_consumer.durable_item_failed", instrument_id=instrument_id,
                    bank_id=bank_id, error=str(exc))


async def run_consumer(
    bank_id: str,
    bootstrap_servers: str,
    immudb=None,
    db=None,
    redis=None,
    config_svc=None,
) -> None:
    """Start the EventConsumer for cts.human.review.{bank_id}. Runs until cancelled."""
    from shared.event_bus.consumer import EventConsumer

    consumer = EventConsumer(
        bootstrap_servers=bootstrap_servers,
        group_id=f"cg-cts-human-review-consumer-{bank_id}",
        bank_id=bank_id,
        topics=[f"cts.human.review.{bank_id}"],
    )
    consumer.connect()
    consumer.register_handler(
        "CTS_HUMAN_REVIEW_REQUIRED",
        lambda env: handle_human_review_event(
            env,
            immudb=immudb,
            db=db,
            redis=redis,
            config_svc=config_svc,
            consumer_bank_id=bank_id,
        ),
    )
    log.info("human_review_consumer.started", bank_id=bank_id)
    await consumer.run()
