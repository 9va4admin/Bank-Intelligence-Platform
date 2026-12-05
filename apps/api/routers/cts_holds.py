"""
CTS Hold Queue · Mismatch Queue · Review Allocation router.

Routes (9):
  POST   /v1/cts/holds/{instrument_id}                 — place hold
  GET    /v1/cts/holds                                  — list active holds
  POST   /v1/cts/holds/{instrument_id}/release          — release hold
  POST   /v1/cts/holds/{instrument_id}/recommendation   — branch recommendation
  GET    /v1/cts/mismatches                             — list held mismatches
  POST   /v1/cts/mismatches/{mismatch_id}/resolve       — resolve mismatch
  POST   /v1/cts/review/{instrument_id}/claim           — reviewer claims instrument
  DELETE /v1/cts/review/{instrument_id}/claim           — reviewer releases claim
  GET    /v1/cts/allocation/status                      — admin: all active claims
"""
from __future__ import annotations

import time as _time
from typing import Literal, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from apps.api.schemas.types import IsoTimestamp, OptIsoTimestamp

from apps.api.routers.cts_deps import get_current_user_context
from shared.messages import get_message
from shared.auth.rbac import UserContext

log = structlog.get_logger()

router_v1 = APIRouter(prefix="/v1/cts", tags=["CTS v1"])


# ---------------------------------------------------------------------------
# Models — Hold Queue
# ---------------------------------------------------------------------------

class HoldItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    hold_id: str
    instrument_id: str
    bank_id: str
    held_by: str
    held_at: float
    iet_deadline: float
    hold_reason: str
    branch_notified_at: Optional[float] = None
    branch_recommendation: Optional[str] = None
    branch_note: Optional[str] = None
    amount_display: str = ""
    payee_display: str = ""
    account_display: str = ""
    queue_tier: str = "standard"


class HoldListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: list[HoldItem]
    total: int
    bank_id: str


class PlaceHoldRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    hold_reason: str
    iet_deadline: float
    branch_email: Optional[str] = None
    branch_phone: Optional[str] = None


class PlaceHoldResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    hold_id: str
    held_at: float
    iet_remaining_seconds: float
    branch_notified: bool


class HoldReleaseRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    branch_note: Optional[str] = None
    branch_recommendation: Optional[str] = None


class HoldReleaseResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    hold_id: str
    released: bool
    hold_duration_seconds: Optional[float] = None
    iet_remaining_at_release: Optional[float] = None


def _own_branches(ctx: UserContext) -> Optional[list]:
    """A branch manager works only their own branches (none assigned = nothing). Other roles are not limited here."""
    return list(ctx.branch_ids) if ctx.role.value == "branch_manager" else None


class HoldRecommendationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    branch_note: Optional[str] = None
    branch_recommendation: Optional[str] = None


class HoldRecommendationResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    hold_id: str
    updated: bool


# ---------------------------------------------------------------------------
# Models — Mismatch Queue
# ---------------------------------------------------------------------------

class MismatchItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    mismatch_id: str
    instrument_id: str
    branch_id: str
    held_at: IsoTimestamp
    status: str
    mismatch_fields: list[str]
    scanner_amount: str
    vision_amount: str
    payee_display: str
    lot_id: Optional[str] = None
    workflow_run_id: Optional[str] = None


class MismatchListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: list[MismatchItem]
    total: int
    bank_id: str


class MismatchResolveRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    action: Literal["GO_AHEAD", "REJECTED"]
    note: Optional[str] = None


class MismatchResolveResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    mismatch_id: str
    action: str
    signal_sent: bool
    released_to_lot: Optional[bool] = None
    message: Optional[str] = None


def mismatch_release_note(action: str) -> tuple:
    """A go-ahead is recorded, but nothing adds the held cheque to a lot yet; say so instead of implying it will go."""
    if action != "GO_AHEAD":
        return None, None
    return False, get_message("CTS_OUT_APPROVED_NOT_IN_LOT")


# ---------------------------------------------------------------------------
# Models — Allocation / Review Claims
# ---------------------------------------------------------------------------

class ClaimResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    claimed: bool
    reviewer_id: Optional[str] = None
    held_by: Optional[str] = None
    message: str


class AllocationStatusItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    reviewer_id: str
    tier: Optional[str] = None
    claimed_at: OptIsoTimestamp = None


class AllocationStatusResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    bank_id: str
    active_claims: list[AllocationStatusItem]
    total: int
    allocation_mode: str = "SELF"
    allocation_strategy: str = "LEAST_LOADED"
    max_per_reviewer: int = 0


class ActiveReviewerItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    reviewer_id: str
    expires_at: float  # Unix timestamp — heartbeat TTL expiry
    pu_ids: list[str] = []   # processing units the reviewer is scoped to ([] or ['ALL'] = any)
    load: int = 0           # claims held right now


class ActiveReviewersResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    bank_id: str
    active_reviewers: list[ActiveReviewerItem]
    total: int


# ---------------------------------------------------------------------------
# Amount-range display helper
# ---------------------------------------------------------------------------

_AMOUNT_RANGE_DISPLAY = {
    "STANDARD": "₹[<1L]",
    "HIGH_VALUE": "₹[1L–5L]",
    "VERY_HIGH_VALUE": "₹[>1Cr]",
}


# ---------------------------------------------------------------------------
# POST /holds/{instrument_id}
# ---------------------------------------------------------------------------

@router_v1.post(
    "/holds/{instrument_id}",
    response_model=PlaceHoldResponse,
    status_code=status.HTTP_201_CREATED,
)
async def place_hold(
    instrument_id: str,
    body: PlaceHoldRequest,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> PlaceHoldResponse:
    bank_id = ctx.bank_id
    reviewer_id = ctx.user_id
    if ctx.role.value not in ("ops_reviewer", "ops_manager"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    pool = getattr(request.app.state, "db_pool_cts", None)
    dispatcher = getattr(request.app.state, "notification_dispatcher", None)
    audit_writer_raw = getattr(request.app.state, "audit_stream_writer", None)

    class _AuditWriterAdapter:
        def __init__(self, writer):
            self._writer = writer

        async def write(self, event_type, bank_id, payload):
            if self._writer is None:
                return
            from shared.audit.audit_event import AuditEvent, AuditEventType
            await self._writer(AuditEvent(
                event_type=getattr(AuditEventType, event_type, AuditEventType.CTS_HOLD_PLACED),
                bank_id=bank_id,
                user_id=reviewer_id,
                payload=payload,
            ))

    class _NullSafeDispatcher:
        def __init__(self, d):
            self._d = d

        async def send(self, req):
            if self._d is not None:
                await self._d.send(req)

    class _DBAdapter:
        def __init__(self, p):
            self._pool = p

        async def execute(self, query, *args):
            if self._pool is None:
                return
            async with self._pool.acquire() as conn:
                await conn.execute(query, *args)

    branch_contact: dict = {}
    if body.branch_email:
        branch_contact["email"] = body.branch_email
    if body.branch_phone:
        branch_contact["phone"] = body.branch_phone

    from modules.cts.hold.hold_service import HoldService
    hold_svc = HoldService(
        db_pool=_DBAdapter(pool),
        dispatcher=_NullSafeDispatcher(dispatcher),
        audit_writer=_AuditWriterAdapter(audit_writer_raw),
    )

    record = await hold_svc.place_hold(
        instrument_id=instrument_id,
        bank_id=bank_id,
        reviewer_id=reviewer_id,
        hold_reason=body.hold_reason,
        iet_deadline=body.iet_deadline,
        branch_contact=branch_contact,
    )

    hold_id = instrument_id  # fallback
    if pool is not None:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT hold_id FROM cts.instrument_holds "
                "WHERE instrument_id = $1 AND bank_id = $2 AND released_at IS NULL "
                "ORDER BY held_at DESC LIMIT 1",
                instrument_id, bank_id,
            )
            if row:
                hold_id = row["hold_id"]

    iet_remaining = max(0.0, body.iet_deadline - _time.time())

    try:
        from temporalio.client import Client as TemporalClient
        from temporalio.exceptions import WorkflowAlreadyStartedError
        from modules.cts.workflows.hold_escalation_workflow import (
            HoldEscalationWorkflow, HoldEscalationInput,
        )
        from shared.config.config_service import config_service
        temporal_address = await config_service.get("temporal.address")
        temporal_client = await TemporalClient.connect(temporal_address)
        escalation_input = HoldEscalationInput(
            instrument_id=instrument_id,
            bank_id=bank_id,
            reviewer_id=reviewer_id,
            iet_deadline=body.iet_deadline,
            held_at=record.held_at,
            branch_email=body.branch_email,
        )
        try:
            await temporal_client.start_workflow(
                HoldEscalationWorkflow.run,
                escalation_input,
                id=f"cts-hold-escalation-{bank_id}-{instrument_id}",
                task_queue=f"cts-processing-{bank_id}",
            )
        except WorkflowAlreadyStartedError:
            # Expected on a retriggered hold: the workflow id is deterministic (per instrument). The prior
            # escalation stands; this is not a failure.
            log.info("hold.escalation.already_started", instrument_id=instrument_id, bank_id=bank_id)
    except Exception as _exc:
        log.warning("hold.escalation.start_failed", instrument_id=instrument_id,
                    bank_id=bank_id, error=str(_exc))

    log.info("cts.hold.placed", instrument_id=instrument_id, bank_id=bank_id, reviewer_id=reviewer_id)
    return PlaceHoldResponse(
        instrument_id=instrument_id,
        hold_id=hold_id,
        held_at=record.held_at,
        iet_remaining_seconds=iet_remaining,
        branch_notified=record.branch_notified_at is not None,
    )


# ---------------------------------------------------------------------------
# GET /holds
# ---------------------------------------------------------------------------

@router_v1.get("/holds", response_model=HoldListResponse)
async def list_holds(
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> HoldListResponse:
    bank_id = ctx.bank_id
    allowed_roles = ("ops_manager", "ops_reviewer", "bank_it_admin", "branch_manager")
    if ctx.role.value not in allowed_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    pool = getattr(request.app.state, "db_pool_cts", None)
    items: list[HoldItem] = []

    if pool is not None:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT
                    h.hold_id, h.instrument_id, h.bank_id, h.held_by,
                    h.held_at, h.iet_deadline, h.hold_reason,
                    h.branch_notified_at, h.branch_recommendation, h.branch_note,
                    i.account_last4, i.amount_range, i.queue_tier
                FROM cts.instrument_holds h
                LEFT JOIN cts.cheque_instruments i
                    ON h.instrument_id = i.instrument_id::TEXT
                    AND i.bank_id = $1
                WHERE h.bank_id = $1
                  AND h.released_at IS NULL
                  AND ($2::text[] IS NULL OR i.branch_id = ANY($2::text[]))
                ORDER BY h.iet_deadline ASC
                """,
                bank_id, _own_branches(ctx),
            )
            for row in rows:
                last4 = row["account_last4"] or "????"
                amount_range = row["amount_range"] or "STANDARD"
                items.append(HoldItem(
                    hold_id=row["hold_id"],
                    instrument_id=row["instrument_id"],
                    bank_id=row["bank_id"],
                    held_by=row["held_by"],
                    held_at=row["held_at"],
                    iet_deadline=row["iet_deadline"],
                    hold_reason=row["hold_reason"],
                    branch_notified_at=row["branch_notified_at"],
                    branch_recommendation=row["branch_recommendation"],
                    branch_note=row["branch_note"],
                    account_display=f"****{last4}",
                    amount_display=_AMOUNT_RANGE_DISPLAY.get(amount_range, "₹[?]"),
                    payee_display="***",
                    queue_tier=row["queue_tier"] or "standard",
                ))

    log.info("cts.holds.listed", bank_id=bank_id, count=len(items))
    return HoldListResponse(items=items, total=len(items), bank_id=bank_id)


# ---------------------------------------------------------------------------
# POST /holds/{instrument_id}/release
# ---------------------------------------------------------------------------

@router_v1.post(
    "/holds/{instrument_id}/release",
    response_model=HoldReleaseResponse,
    status_code=status.HTTP_200_OK,
)
async def release_hold(
    instrument_id: str,
    body: HoldReleaseRequest,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> HoldReleaseResponse:
    bank_id = ctx.bank_id
    reviewer_id = ctx.user_id
    if ctx.role.value not in ("ops_manager", "ops_reviewer"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail=get_message("API_OPS_MANAGER_OR_OPS_REVIEWER"))

    pool = getattr(request.app.state, "db_pool_cts", None)
    hold_id: Optional[str] = None

    if pool is not None:
        now = _time.time()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE cts.instrument_holds
                   SET released_at = $1,
                       released_by = $2,
                       branch_note = COALESCE($3, branch_note),
                       branch_recommendation = COALESCE($4, branch_recommendation)
                 WHERE instrument_id = $5
                   AND bank_id = $6
                   AND released_at IS NULL
                RETURNING hold_id
                """,
                now, reviewer_id,
                body.branch_note, body.branch_recommendation,
                instrument_id, bank_id,
            )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=get_message("API_ACTIVE_HOLD_NOT_FOUND_FOR"),
            )
        hold_id = row["hold_id"]

        from shared.audit.audit_event import AuditEvent, AuditEventType
        audit_writer = getattr(request.app.state, "audit_stream_writer", None)
        if audit_writer is not None:
            audit_event = AuditEvent(
                event_type=AuditEventType.CTS_HOLD_RELEASED,
                bank_id=bank_id,
                user_id=reviewer_id,
                payload={
                    "instrument_id": instrument_id,
                    "hold_id": hold_id,
                    "released_by": reviewer_id,
                    "branch_note": body.branch_note,
                    "branch_recommendation": body.branch_recommendation,
                },
            )
            await audit_writer(audit_event)

    hold_id = hold_id or instrument_id

    try:
        from temporalio.client import Client as TemporalClient
        from modules.cts.workflows.hold_escalation_workflow import HoldEscalationWorkflow
        from shared.config.config_service import config_service
        temporal_address = await config_service.get("temporal.address")
        temporal_client = await TemporalClient.connect(temporal_address)
        handle = temporal_client.get_workflow_handle(
            f"cts-hold-escalation-{bank_id}-{instrument_id}"
        )
        await handle.signal(HoldEscalationWorkflow.released)
    except Exception as _exc:
        log.warning("hold.escalation.signal_failed", instrument_id=instrument_id,
                    bank_id=bank_id, error=str(_exc))

    log.info("cts.hold.released", instrument_id=instrument_id, bank_id=bank_id, released_by=reviewer_id)
    return HoldReleaseResponse(instrument_id=instrument_id, hold_id=hold_id, released=True)


# ---------------------------------------------------------------------------
# POST /holds/{instrument_id}/recommendation
# ---------------------------------------------------------------------------

@router_v1.post(
    "/holds/{instrument_id}/recommendation",
    response_model=HoldRecommendationResponse,
    status_code=status.HTTP_200_OK,
)
async def submit_hold_recommendation(
    instrument_id: str,
    body: HoldRecommendationRequest,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> HoldRecommendationResponse:
    bank_id = ctx.bank_id
    if ctx.role.value not in ("ops_manager", "ops_reviewer", "branch_manager"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    pool = getattr(request.app.state, "db_pool_cts", None)
    hold_id: Optional[str] = None

    if pool is not None:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE cts.instrument_holds
                   SET branch_note = COALESCE($1, branch_note),
                       branch_recommendation = COALESCE($2, branch_recommendation)
                 WHERE instrument_id = $3
                   AND bank_id = $4
                   AND released_at IS NULL
                   AND ($5::text[] IS NULL OR EXISTS (
                        SELECT 1 FROM cts.cheque_instruments i
                         WHERE i.bank_id = $4 AND i.instrument_id::text = $3 AND i.branch_id = ANY($5::text[])))
                RETURNING hold_id
                """,
                body.branch_note, body.branch_recommendation,
                instrument_id, bank_id, _own_branches(ctx),
            )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=get_message("API_ACTIVE_HOLD_NOT_FOUND_FOR"),
            )
        hold_id = row["hold_id"]

        from shared.audit.audit_event import AuditEvent, AuditEventType
        audit_writer = getattr(request.app.state, "audit_stream_writer", None)
        if audit_writer is not None:
            audit_event = AuditEvent(
                event_type=AuditEventType.CTS_HOLD_PLACED,
                bank_id=bank_id,
                user_id=ctx.user_id,
                payload={
                    "instrument_id": instrument_id,
                    "hold_id": hold_id,
                    "branch_recommendation": body.branch_recommendation,
                    "action": "RECOMMENDATION_UPDATED",
                },
            )
            await audit_writer(audit_event)

    hold_id = hold_id or instrument_id
    log.info("cts.hold.recommendation_updated", instrument_id=instrument_id,
             bank_id=bank_id, recommendation=body.branch_recommendation)
    return HoldRecommendationResponse(instrument_id=instrument_id, hold_id=hold_id, updated=True)


# ---------------------------------------------------------------------------
# GET /mismatches
# ---------------------------------------------------------------------------

@router_v1.get("/mismatches", response_model=MismatchListResponse)
async def list_mismatches(
    request: Request,
    branch_id: Optional[str] = None,
    ctx: UserContext = Depends(get_current_user_context),
) -> MismatchListResponse:
    bank_id = ctx.bank_id
    allowed_roles = ("ops_manager", "ops_reviewer", "bank_it_admin", "branch_manager")
    if ctx.role.value not in allowed_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    pool = getattr(request.app.state, "db_pool_cts", None)
    items: list[MismatchItem] = []

    if pool is not None:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT mismatch_id, instrument_id, branch_id, held_at, status,
                       mismatch_fields, vision_finding, scanner_data, lot_id, workflow_run_id
                FROM cts.mismatch_queue
                WHERE bank_id = $1 AND status = 'HELD'
                  AND ($2::text IS NULL OR branch_id = $2)
                  AND ($3::text[] IS NULL OR branch_id = ANY($3::text[]))
                ORDER BY held_at ASC
                """,
                bank_id, branch_id, _own_branches(ctx),
            )
            for row in rows:
                vf = row["vision_finding"] or {}
                sd = row["scanner_data"] or {}
                items.append(MismatchItem(
                    mismatch_id=row["mismatch_id"],
                    instrument_id=row["instrument_id"],
                    branch_id=row["branch_id"],
                    held_at=str(row["held_at"]),
                    status=row["status"],
                    mismatch_fields=row["mismatch_fields"] or [],
                    scanner_amount=sd.get("amount_figures", "—"),
                    vision_amount=vf.get("amount_figures", "—"),
                    payee_display=sd.get("payee_masked", "***"),
                    lot_id=row["lot_id"],
                    workflow_run_id=row["workflow_run_id"],
                ))

    log.info("cts.mismatches.listed", bank_id=bank_id, count=len(items))
    return MismatchListResponse(items=items, total=len(items), bank_id=bank_id)


# ---------------------------------------------------------------------------
# POST /mismatches/{mismatch_id}/resolve
# ---------------------------------------------------------------------------

@router_v1.post(
    "/mismatches/{mismatch_id}/resolve",
    response_model=MismatchResolveResponse,
    status_code=status.HTTP_200_OK,
)
async def resolve_mismatch(
    mismatch_id: str,
    body: MismatchResolveRequest,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> MismatchResolveResponse:
    bank_id = ctx.bank_id
    user_id = ctx.user_id
    if ctx.role.value not in ("ops_manager", "ops_reviewer", "branch_manager"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    pool = getattr(request.app.state, "db_pool_cts", None)
    signal_sent = False

    if pool is not None:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT mismatch_id, branch_id, workflow_run_id
                FROM cts.mismatch_queue
                WHERE mismatch_id = $1 AND bank_id = $2 AND status = 'HELD'
                  AND ($3::text[] IS NULL OR branch_id = ANY($3::text[]))
                """,
                mismatch_id, bank_id, _own_branches(ctx),
            )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=get_message("API_MISMATCH_NOT_FOUND_OR_ALREADY"),
            )

        branch_id_val = row["branch_id"]
        workflow_run_id = row["workflow_run_id"]

        temporal_client = getattr(request.app.state, "temporal_client", None)
        if temporal_client is not None and workflow_run_id:
            try:
                from modules.cts.workflows.mismatch_resolution_workflow import (
                    MismatchResolutionWorkflow, MismatchSignal,
                )
                workflow_id = f"cts-mismatch-{bank_id}-{branch_id_val}-{mismatch_id}"
                handle = temporal_client.get_workflow_handle(
                    workflow_id, run_id=workflow_run_id
                )
                await handle.signal(
                    MismatchResolutionWorkflow.resolve,
                    MismatchSignal(action=body.action, resolved_by=user_id),
                )
                signal_sent = True
            except Exception as exc:
                log.error("cts.mismatch.signal_failed", mismatch_id=mismatch_id, error=str(exc))

        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE cts.mismatch_queue
                   SET status = $1, resolved_at = NOW(), resolved_by = $2, resolution_note = $3
                 WHERE mismatch_id = $4 AND bank_id = $5
                """,
                body.action, user_id, body.note, mismatch_id, bank_id,
            )

        from shared.audit.audit_event import AuditEvent, AuditEventType
        audit_writer = getattr(request.app.state, "audit_stream_writer", None)
        if audit_writer is not None:
            audit_event = AuditEvent(
                event_type=AuditEventType.CTS_LOCK_ACQUIRED,
                bank_id=bank_id,
                user_id=user_id,
                payload={
                    "mismatch_id": mismatch_id,
                    "action": body.action,
                    "note": body.note,
                    "signal_sent": signal_sent,
                },
            )
            await audit_writer(audit_event)

    log.info("cts.mismatch.resolved", mismatch_id=mismatch_id,
             action=body.action, bank_id=bank_id, resolved_by=user_id)
    released, note = mismatch_release_note(body.action)
    return MismatchResolveResponse(mismatch_id=mismatch_id, action=body.action, signal_sent=signal_sent,
                                   released_to_lot=released, message=note)


async def _cts_config(request, bank_id: str) -> dict:
    config_svc = getattr(request.app.state, "config_service", None)
    if config_svc is None:
        return {}
    try:
        return await config_svc.get_cts_config(bank_id)
    except Exception:  # noqa: BLE001 - allocation falls back to its defaults
        return {}


def _subscriptions(request, redis):
    from modules.cts.allocation.subscriptions import SubscriptionStore
    return SubscriptionStore(getattr(request.app.state, "db_pool_cts", None), redis=redis)


# ---------------------------------------------------------------------------
# POST /review/{instrument_id}/claim
# ---------------------------------------------------------------------------

@router_v1.post(
    "/review/{instrument_id}/claim",
    response_model=ClaimResponse,
    status_code=status.HTTP_200_OK,
)
async def claim_instrument(
    instrument_id: str,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> ClaimResponse:
    bank_id = ctx.bank_id
    reviewer_id = ctx.user_id
    if ctx.role.value not in ("ops_reviewer", "ops_manager"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    redis = getattr(request.app.state, "redis_cts", None)

    class _NullRedis:
        async def get(self, key):
            return None

        async def set(self, key, value, ex=None, nx=False, xx=False):
            return True

        async def delete(self, key):
            return 0

        async def scan(self, cursor, match=None, count=None):
            return (0, [])

    from modules.cts.allocation.lock_service import LockService
    from modules.cts.allocation.allocation_service import AllocationService
    lock_svc = LockService(redis_client=redis if redis is not None else _NullRedis())
    alloc_svc = AllocationService(lock_service=lock_svc)

    cts_config: dict = {}
    config_svc = getattr(request.app.state, "config_service", None)
    if config_svc is not None:
        try:
            cts_config = await config_svc.get_cts_config(bank_id)
        except Exception:
            pass

    if redis is not None:
        subs = _subscriptions(request, redis)
        alloc_svc = AllocationService(lock_service=lock_svc, subscriptions=subs)
        # Reviewers work only the buckets an admin connected them to (plus MISC); managers and admins are unrestricted.
        reviewer_buckets = None
        if cts_config.get("bucket_routing_enabled") and ctx.role.value == "ops_reviewer":
            reviewer_buckets = await subs.get_reviewer_buckets(bank_id, reviewer_id)
        result = await alloc_svc.claim(
            instrument_id, reviewer_id, cts_config, bank_id=bank_id,
            reviewer_pus=list(getattr(ctx, "pu_ids", None) or []),
            reviewer_buckets=reviewer_buckets,
        )
        if result.reason == "PU_RESTRICTED":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=get_message("CTS_WF_REVIEW_PU_NOT_SCOPED"))
        if result.reason == "NOT_SUBSCRIBED":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=get_message("API_THIS_CHEQUE_IS_IN_A"))
        if result.reason == "FOUR_EYES":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=get_message("CTS_WF_REVIEW_MAKER_CANNOT_CHECK"))
    else:
        result = await alloc_svc.claim(instrument_id, reviewer_id, cts_config)

    from shared.audit.audit_event import AuditEvent, AuditEventType
    audit_writer = getattr(request.app.state, "audit_stream_writer", None)
    if audit_writer is not None:
        audit_event = AuditEvent(
            event_type=AuditEventType.CTS_ALLOC_CLAIMED if result.claimed else AuditEventType.CTS_LOCK_ACQUIRED,
            bank_id=bank_id,
            user_id=reviewer_id,
            payload={
                "instrument_id": instrument_id,
                "reviewer_id": reviewer_id,
                "claimed": result.claimed,
                "held_by": result.held_by,
                "allocation_mode": cts_config.get("allocation_mode", "SELF"),
            },
        )
        await audit_writer(audit_event)

    db_pool = getattr(request.app.state, "db_pool_cts", None)
    if result.claimed and db_pool is not None:
        try:   # best-effort: the claim itself is the lock above
            from modules.cts.review_queue import DIRECTIONS, assign_by_instrument
            async with db_pool.acquire() as conn:
                for direction in DIRECTIONS:
                    if await assign_by_instrument(conn, bank_id=bank_id, direction=direction,
                                                  instrument_ref=instrument_id, reviewer_id=reviewer_id):
                        break
        except Exception as exc:  # noqa: BLE001
            log.warning("cts.alloc.claim_record_failed", instrument_id=instrument_id, error=str(exc))

    if result.claimed:
        log.info("cts.alloc.claimed", instrument_id=instrument_id,
                 reviewer_id=reviewer_id, bank_id=bank_id)
        return ClaimResponse(
            instrument_id=instrument_id, claimed=True,
            reviewer_id=reviewer_id, message=get_message("API_CLAIMED_SUCCESSFULLY"),
        )

    log.info("cts.alloc.claim_rejected", instrument_id=instrument_id,
             reviewer_id=reviewer_id, held_by=result.held_by)
    return ClaimResponse(
        instrument_id=instrument_id, claimed=False,
        held_by=result.held_by, message=get_message("API_ALREADY_CLAIMED_BY_ANOTHER_REVIEWER"),
    )


# ---------------------------------------------------------------------------
# DELETE /review/{instrument_id}/claim
# ---------------------------------------------------------------------------

@router_v1.delete(
    "/review/{instrument_id}/claim",
    response_model=ClaimResponse,
    status_code=status.HTTP_200_OK,
)
async def unclaim_instrument(
    instrument_id: str,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> ClaimResponse:
    bank_id = ctx.bank_id
    reviewer_id = ctx.user_id
    if ctx.role.value not in ("ops_reviewer", "ops_manager"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    redis = getattr(request.app.state, "redis_cts", None)

    class _NullRedis:
        async def get(self, key): return None
        async def set(self, key, value, ex=None, nx=False, xx=False): return True
        async def delete(self, key): return 0
        async def scan(self, cursor, match=None, count=None): return (0, [])

    from modules.cts.allocation.lock_service import LockService
    from modules.cts.allocation.allocation_service import AllocationService
    lock_svc = LockService(redis_client=redis if redis is not None else _NullRedis())
    alloc_svc = AllocationService(lock_service=lock_svc)

    cts_config = await _cts_config(request, bank_id) if redis is not None else {}
    if redis is not None:
        alloc_svc = AllocationService(lock_service=lock_svc, subscriptions=_subscriptions(request, redis))
    await alloc_svc.unclaim(instrument_id, reviewer_id, cts_config, bank_id=bank_id if redis is not None else None)

    from shared.audit.audit_event import AuditEvent, AuditEventType
    audit_writer = getattr(request.app.state, "audit_stream_writer", None)
    if audit_writer is not None:
        audit_event = AuditEvent(
            event_type=AuditEventType.CTS_ALLOC_UNCLAIMED,
            bank_id=bank_id,
            user_id=reviewer_id,
            payload={"instrument_id": instrument_id, "unclaimed_by": reviewer_id},
        )
        await audit_writer(audit_event)

    log.info("cts.alloc.unclaimed", instrument_id=instrument_id,
             reviewer_id=reviewer_id, bank_id=bank_id)
    return ClaimResponse(instrument_id=instrument_id, claimed=False, message=get_message("API_RELEASED_SUCCESSFULLY"))


# ---------------------------------------------------------------------------
# GET /allocation/status
# ---------------------------------------------------------------------------

@router_v1.get(
    "/allocation/status",
    response_model=AllocationStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def get_allocation_status(
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> AllocationStatusResponse:
    bank_id = ctx.bank_id
    if ctx.role.value not in ("ops_manager", "bank_it_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    redis = getattr(request.app.state, "redis_cts", None)
    claims: list[AllocationStatusItem] = []

    if redis is not None:
        from modules.cts.allocation.lock_service import LockService, LOCK_KEY_PREFIX
        pattern = f"{LOCK_KEY_PREFIX}*"
        cursor = 0
        while True:
            cursor, keys = await redis.scan(cursor, match=pattern, count=100)
            for key in keys:
                raw = await redis.get(key)
                if raw is None:
                    continue
                key_str = key.decode() if isinstance(key, bytes) else key
                instrument_id = key_str[len(LOCK_KEY_PREFIX):]
                reviewer_id_val = raw.decode() if isinstance(raw, bytes) else str(raw)
                claims.append(AllocationStatusItem(
                    instrument_id=instrument_id,
                    reviewer_id=reviewer_id_val,
                ))
            if cursor == 0:
                break

    cts_config: dict = {}
    config_svc = getattr(request.app.state, "config_service", None)
    if config_svc is not None:
        try:
            cts_config = await config_svc.get_cts_config(bank_id)
        except Exception:
            pass

    log.info("cts.alloc.status", bank_id=bank_id, active_claims=len(claims))
    return AllocationStatusResponse(
        bank_id=bank_id, active_claims=claims, total=len(claims),
        allocation_mode=cts_config.get("allocation_mode", "SELF"),
        allocation_strategy=cts_config.get("allocation_strategy", "LEAST_LOADED"),
        max_per_reviewer=int(cts_config.get("allocation_max_per_reviewer", 0) or 0),
    )


# ---------------------------------------------------------------------------
# GET /allocation/reviewers  — admin: who is currently online (heartbeat pool)
#
# Returns every ops_reviewer whose heartbeat hasn't expired (5-min TTL refreshed
# on every queue poll). The ops_manager uses this to:
#   - Know who is available before manually assigning work
#   - Understand why AUTO mode may have no candidates
#   - Decide whether to call someone in before the IET window closes
# ---------------------------------------------------------------------------

@router_v1.get(
    "/allocation/reviewers",
    response_model=ActiveReviewersResponse,
    status_code=status.HTTP_200_OK,
)
async def get_active_reviewers(
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> ActiveReviewersResponse:
    bank_id = ctx.bank_id
    if ctx.role.value not in ("ops_manager", "bank_it_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    redis = getattr(request.app.state, "redis_cts", None)
    reviewers: list[ActiveReviewerItem] = []

    if redis is not None:
        import time as _time
        from modules.cts.allocation.lock_service import LockService, _HEARTBEAT_KEY_PREFIX
        lock_svc = LockService(redis_client=redis)
        key = f"{_HEARTBEAT_KEY_PREFIX}{bank_id}"
        now_ts = _time.time()
        # Purge expired members first
        await redis.zremrangebyscore(key, "-inf", now_ts)
        # Return remaining with their expiry scores
        raw = await redis.zrange(key, 0, -1, withscores=True)
        ids = [m.decode() if isinstance(m, bytes) else m for m, _ in raw]
        pus_by = await lock_svc.get_reviewer_pus(bank_id)
        loads = await lock_svc.reviewer_loads(ids)
        for reviewer_id_val, (_, score) in zip(ids, raw):
            reviewers.append(ActiveReviewerItem(
                reviewer_id=reviewer_id_val, expires_at=score,
                pu_ids=pus_by.get(reviewer_id_val, []), load=loads.get(reviewer_id_val, 0)))

    log.info("cts.alloc.reviewers", bank_id=bank_id, online=len(reviewers))
    return ActiveReviewersResponse(bank_id=bank_id, active_reviewers=reviewers, total=len(reviewers))


# ---------------------------------------------------------------------------
# DELETE /admin/review/{instrument_id}/claim  — admin force-release
#
# Separate endpoint from the reviewer self-unclaim (DELETE /review/{id}/claim).
# The self-unclaim is owner-guarded (only the holder can release their own lock).
# This endpoint ignores ownership — it always releases, regardless of who holds it.
# Only ops_manager and bank_it_admin may call this.
# Every call is audited to Immudb with the admin's user_id and the previous holder.
# ---------------------------------------------------------------------------

@router_v1.delete(
    "/admin/review/{instrument_id}/claim",
    response_model=ClaimResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_force_release_claim(
    instrument_id: str,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> ClaimResponse:
    bank_id = ctx.bank_id
    admin_id = ctx.user_id
    if ctx.role.value not in ("ops_manager", "bank_it_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    redis = getattr(request.app.state, "redis_cts", None)

    class _NullRedis:
        async def get(self, key): return None
        async def set(self, key, value, ex=None, nx=False, xx=False): return True
        async def delete(self, key): return 0
        async def scan(self, cursor, match=None, count=None): return (0, [])
        async def expire(self, key, ttl): return 0
        async def zadd(self, key, mapping): return 0
        async def zremrangebyscore(self, key, mn, mx): return 0
        async def zrange(self, key, start, end): return []

    from modules.cts.allocation.lock_service import LockService
    lock_svc = LockService(redis_client=redis if redis is not None else _NullRedis())

    # Capture who held the lock before releasing (for the audit record)
    previous_holder = await lock_svc.get_lock_holder(instrument_id)

    await lock_svc.force_release(instrument_id, bank_id=bank_id if redis is not None else None)
    if redis is not None:
        cts_config = await _cts_config(request, bank_id)
        if cts_config.get("bucket_routing_enabled"):
            from modules.cts.allocation.allocation_service import AllocationService
            await AllocationService(lock_svc, subscriptions=_subscriptions(request, redis)).move_to_misc(bank_id, instrument_id)

    from shared.audit.audit_event import AuditEvent, AuditEventType
    audit_writer = getattr(request.app.state, "audit_stream_writer", None)
    if audit_writer is not None:
        audit_event = AuditEvent(
            event_type=AuditEventType.CTS_ALLOC_UNCLAIMED,
            bank_id=bank_id,
            user_id=admin_id,
            payload={
                "instrument_id": instrument_id,
                "force_released_by": admin_id,
                "previous_holder": previous_holder,
                "action": "ADMIN_FORCE_RELEASE",
            },
        )
        await audit_writer(audit_event)

    log.info(
        "cts.alloc.force_released",
        instrument_id=instrument_id,
        admin_id=admin_id,
        previous_holder=previous_holder,
        bank_id=bank_id,
    )
    return ClaimResponse(
        instrument_id=instrument_id,
        claimed=False,
        message=get_message("API_FORCE_RELEASED_WAS_HELD_BY", value=previous_holder or 'nobody'),
    )


# ---------------------------------------------------------------------------
# POST /admin/review/{instrument_id}/assign   (admin assign / reassign)
# ---------------------------------------------------------------------------
# Only ops_manager and bank_it_admin. The target must be a known reviewer of this bank (currently logged in, or a
# registered ops_reviewer / ops_manager account) and must be allowed to work the cheque's processing unit. The item is
# pinned (never moved by the rebalancer) and the assignment is audited with the admin, the assignee and the previous holder.

class AssignRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    reviewer_id: str = Field(min_length=1, max_length=128)


class AssignResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    reviewer_id: str
    previous_holder: Optional[str] = None
    message: str


@router_v1.post(
    "/admin/review/{instrument_id}/assign",
    response_model=AssignResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_assign_review(
    instrument_id: str,
    body: AssignRequest,
    request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> AssignResponse:
    bank_id = ctx.bank_id
    admin_id = ctx.user_id
    if ctx.role.value not in ("ops_manager", "bank_it_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))

    redis = getattr(request.app.state, "redis_cts", None)
    if redis is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=get_message("API_ALLOCATION_STORE_UNAVAILABLE"))

    from modules.cts.allocation.lock_service import LockService
    from modules.cts.allocation.allocation_service import AllocationService, pu_allows
    lock_svc = LockService(redis_client=redis)
    alloc_svc = AllocationService(lock_service=lock_svc)

    target = body.reviewer_id
    active = await lock_svc.get_active_reviewers(bank_id)
    known = target in active
    if not known:
        db = getattr(request.app.state, "db_pool_cts", None)
        if db is not None:
            try:
                async with db.acquire() as conn:
                    known = bool(await conn.fetchval(
                        "SELECT 1 FROM platform.local_auth_accounts WHERE bank_id = $1 AND user_id = $2 "
                        "AND role IN ('ops_reviewer', 'ops_manager') LIMIT 1", bank_id, target))
            except Exception:  # noqa: BLE001 - an unreachable directory means we cannot vouch for the target
                known = False
    if not known:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=get_message("API_REVIEWER_NOT_FOUND_FOR_THIS"))

    pus = (await lock_svc.get_reviewer_pus(bank_id)).get(target)
    meta = await lock_svc.get_item_meta(bank_id, instrument_id)
    if pus is not None and not pu_allows(meta.get("pu_id"), pus):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=get_message("CTS_WF_ASSIGN_REVIEWER_PU_NOT_SCOPED"))

    cts_config = await _cts_config(request, bank_id)
    alloc_svc = AllocationService(lock_service=lock_svc, subscriptions=_subscriptions(request, redis))
    if not await alloc_svc.can_take(bank_id, instrument_id, target, cts_config):
        maker = (await lock_svc.get_item_meta(bank_id, instrument_id)).get("maker_id")
        if maker == target:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=get_message("CTS_WF_ASSIGN_REVIEWER_WAS_MAKER"))
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=get_message("API_THAT_REVIEWER_IS_NOT_CONNECTED"))

    previous_holder = await alloc_svc.assign(instrument_id, target, cts_config, bank_id=bank_id)

    from shared.audit.audit_event import AuditEvent, AuditEventType
    audit_writer = getattr(request.app.state, "audit_stream_writer", None)
    if audit_writer is not None:
        await audit_writer(AuditEvent(
            event_type=AuditEventType.CTS_ALLOC_CLAIMED,
            bank_id=bank_id,
            user_id=admin_id,
            payload={
                "instrument_id": instrument_id,
                "action": "ADMIN_ASSIGN",
                "assigned_to": target,
                "assigned_by": admin_id,
                "previous_holder": previous_holder,
            },
        ))

    log.info("cts.alloc.admin_assigned", instrument_id=instrument_id, assigned_to=target,
             admin_id=admin_id, previous_holder=previous_holder, bank_id=bank_id)
    return AssignResponse(
        instrument_id=instrument_id, reviewer_id=target, previous_holder=previous_holder,
        message=get_message("API_ASSIGNED_TO_WAS_HELD_BY", target=target, value=previous_holder or 'nobody'),
    )


# ---------------------------------------------------------------------------
# Buckets: admin connects reviewers to buckets; reviewers can see their own
# ---------------------------------------------------------------------------

class BucketsRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    buckets: list[str]


class BucketsResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    reviewer_id: str
    buckets: list[str]


class BucketSubscriber(BaseModel):
    model_config = ConfigDict(frozen=True)
    reviewer_id: str
    online: bool
    load: int = 0


class BucketOverviewItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    bucket: str
    subscribers: list[BucketSubscriber]


class BucketOverviewResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    bank_id: str
    routing_enabled: bool
    buckets: list[BucketOverviewItem]


_BUCKET_ADMIN_ROLES = ("ops_manager", "bank_it_admin")


@router_v1.get("/admin/buckets", response_model=BucketOverviewResponse, status_code=status.HTTP_200_OK)
async def admin_bucket_overview(
    request: Request, ctx: UserContext = Depends(get_current_user_context),
) -> BucketOverviewResponse:
    if ctx.role.value not in _BUCKET_ADMIN_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))
    redis = getattr(request.app.state, "redis_cts", None)
    cts_config = await _cts_config(request, ctx.bank_id)
    from modules.cts.allocation.lock_service import LockService
    online = set(await LockService(redis).get_active_reviewers(ctx.bank_id)) if redis is not None else set()
    loads = await LockService(redis).reviewer_loads(sorted(online)) if redis is not None else {}
    by_bucket = await _subscriptions(request, redis).get_all(ctx.bank_id)
    return BucketOverviewResponse(
        bank_id=ctx.bank_id,
        routing_enabled=bool(cts_config.get("bucket_routing_enabled", False)),
        buckets=[BucketOverviewItem(bucket=b, subscribers=[
            BucketSubscriber(reviewer_id=r, online=r in online, load=loads.get(r, 0)) for r in who])
            for b, who in by_bucket.items()],
    )


@router_v1.get("/admin/reviewers/{reviewer_id}/buckets", response_model=BucketsResponse, status_code=status.HTTP_200_OK)
async def admin_get_reviewer_buckets(
    reviewer_id: str, request: Request, ctx: UserContext = Depends(get_current_user_context),
) -> BucketsResponse:
    if ctx.role.value not in _BUCKET_ADMIN_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))
    redis = getattr(request.app.state, "redis_cts", None)
    return BucketsResponse(reviewer_id=reviewer_id,
                           buckets=await _subscriptions(request, redis).get_reviewer_buckets(ctx.bank_id, reviewer_id))


@router_v1.put("/admin/reviewers/{reviewer_id}/buckets", response_model=BucketsResponse, status_code=status.HTTP_200_OK)
async def admin_set_reviewer_buckets(
    reviewer_id: str, body: BucketsRequest, request: Request,
    ctx: UserContext = Depends(get_current_user_context),
) -> BucketsResponse:
    """Replace the set of buckets a reviewer works. Only ops_manager and bank_it_admin; audited."""
    if ctx.role.value not in _BUCKET_ADMIN_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("AUTH_INSUFFICIENT_PERMISSIONS"))
    bank_id = ctx.bank_id
    redis = getattr(request.app.state, "redis_cts", None)
    from modules.cts.allocation.subscriptions import InvalidBucketError

    known = False
    if redis is not None:
        from modules.cts.allocation.lock_service import LockService
        known = reviewer_id in await LockService(redis).get_active_reviewers(bank_id)
    if not known:
        db = getattr(request.app.state, "db_pool_cts", None)
        if db is not None:
            try:
                async with db.acquire() as conn:
                    known = bool(await conn.fetchval(
                        "SELECT 1 FROM platform.local_auth_accounts WHERE bank_id = $1 AND user_id = $2 "
                        "AND role IN ('ops_reviewer', 'ops_manager') LIMIT 1", bank_id, reviewer_id))
            except Exception:  # noqa: BLE001
                known = False
    if not known:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=get_message("API_REVIEWER_NOT_FOUND_FOR_THIS"))

    store = _subscriptions(request, redis)
    try:
        added, removed = await store.set_reviewer_buckets(bank_id, reviewer_id, body.buckets, changed_by=ctx.user_id)
    except InvalidBucketError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    from shared.audit.audit_event import AuditEvent, AuditEventType
    audit_writer = getattr(request.app.state, "audit_stream_writer", None)
    if audit_writer is not None:
        await audit_writer(AuditEvent(
            event_type=AuditEventType.CTS_ALLOC_CLAIMED, bank_id=bank_id, user_id=ctx.user_id,
            payload={"action": "BUCKET_SUBSCRIPTIONS_SET", "reviewer_id": reviewer_id, "added": added,
                     "removed": removed, "changed_by": ctx.user_id},
        ))
    log.info("cts.alloc.buckets_set", reviewer_id=reviewer_id, added=added, removed=removed, admin_id=ctx.user_id)
    return BucketsResponse(reviewer_id=reviewer_id, buckets=await store.get_reviewer_buckets(bank_id, reviewer_id))


@router_v1.get("/me/buckets", response_model=BucketsResponse, status_code=status.HTTP_200_OK)
async def my_buckets(request: Request, ctx: UserContext = Depends(get_current_user_context)) -> BucketsResponse:
    redis = getattr(request.app.state, "redis_cts", None)
    return BucketsResponse(reviewer_id=ctx.user_id,
                           buckets=await _subscriptions(request, redis).get_reviewer_buckets(ctx.bank_id, ctx.user_id))
