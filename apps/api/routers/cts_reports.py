"""
CTS reports — 3 routes. Access and scope rules live in modules/cts/report_service.py.

  GET /v1/cts/reports                    the reports this user may open
  GET /v1/cts/reports/{report_id}        one page of rows
  GET /v1/cts/reports/{report_id}/csv    download (audited; refused if it cannot be audited)
"""
from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any, List, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict

from modules.cts import report_service as rs
from shared.audit.audit_event import AuditEvent, AuditEventType
from modules.cts.outward_sessions import parse_cutoffs
from shared.auth.rbac import UserContext
from shared.config.config_service import config_service
from shared.messages import get_message

from .cts_deps import get_current_user_context

log = structlog.get_logger()
router_v1 = APIRouter(prefix="/v1/cts/reports", tags=["CTS Reports v1"])

_EXPORT_MAX_ROWS = 10_000


class ReportColumn(BaseModel):
    model_config = ConfigDict(frozen=True)
    field: str
    label: str


class ReportSummary(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    title: str
    columns: List[ReportColumn]


class ReportListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    reports: List[ReportSummary]


class ReportResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    title: str
    columns: List[ReportColumn]
    rows: List[List[Any]]                 # null = not recorded
    date_from: dt.date
    date_to: dt.date
    next_cursor: Optional[str] = None
    by_sub_member: bool = False           # this caller may narrow this report to one sub-member
    by_user: bool = False                 # this report can be narrowed to one user


def _summary(report: rs.Report) -> ReportSummary:
    return ReportSummary(id=report.id, title=get_message(report.title_key),
                         columns=[ReportColumn(field=f, label=get_message(k)) for f, k in report.columns])


async def _settings(bank_id: str) -> rs.Settings:
    default = rs.Settings()
    try:
        cfg = await config_service.get_cts_config(bank_id)
        return rs.Settings(
            timezone=str(cfg.get("outward_session_timezone", default.timezone)),
            near_miss_minutes=int(cfg.get("report_near_miss_minutes", default.near_miss_minutes)),
            fraud_threshold=float(cfg.get("human_review_fraud_threshold", default.fraud_threshold)),
            custody_hold_days=int(cfg.get("custody_branch_hold_days", default.custody_hold_days)),
            pps_min_amount=float(cfg.get("pps_mandatory_threshold", default.pps_min_amount)),
            cutoffs=tuple(f"{h:02d}:{m:02d}" for h, m in parse_cutoffs(cfg.get("outward_session_cutoffs", default.cutoffs))),
        )
    except Exception as exc:  # noqa: BLE001 - a report still opens with the standard values
        log.warning("cts.report_settings_unavailable", bank_id=bank_id, error=type(exc).__name__)
        return default


async def _reports(ctx: UserContext) -> list:
    """The bank decides in the admin screen whether compliance officers see the user activity report."""
    allowed = False
    try:
        cfg = await config_service.get_cts_config(ctx.bank_id)
        allowed = str(cfg.get("activity_report_compliance_access", False)).lower() == "true"
    except Exception as exc:  # noqa: BLE001 - cannot tell: not allowed
        log.warning("cts.report_access_setting_unavailable", bank_id=ctx.bank_id, error=type(exc).__name__)
    return rs.reports_for(ctx, activity_for_compliance=allowed)


def _unavailable() -> HTTPException:
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=get_message("API_REPORT_UNAVAILABLE"))


async def _run(request: Request, ctx: UserContext, report_id: str, date_from: Optional[dt.date],
               date_to: Optional[dt.date], pu: Optional[str], branch: Optional[str], smb: Optional[str],
               limit: int, offset: int, person: Optional[str] = None):
    report = next((r for r in await _reports(ctx) if r.id == report_id), None)
    if report is None:       # not allowed and not existing look the same
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=get_message("API_REPORT_NOT_FOUND"))
    settings = await _settings(ctx.bank_id)
    date_to = date_to or dt.datetime.now(dt.timezone.utc).date()
    date_from = date_from or date_to - dt.timedelta(days=6)
    if date_from > date_to or (date_to - date_from).days > 366:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=get_message("API_REPORT_BAD_DATES"))
    date_from, date_to = rs.clamp_dates(ctx, date_from, date_to)

    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is None:
        raise _unavailable()
    try:
        async with pool.acquire() as conn:
            sponsor = None
            if rs.is_sub_member(ctx):
                sponsor = await conn.fetchval(
                    "SELECT bank_id FROM cts.sub_member_banks WHERE sub_member_id = $1 LIMIT 1", ctx.bank_id)
            sql, args = rs.build_query(report, ctx, date_from=date_from, date_to=date_to, settings=settings,
                                       sponsor_bank_id=sponsor, pu=pu, branch=branch, smb=smb, person=person,
                                       limit=limit, offset=offset)
            found = await conn.fetch(sql, *args)
    except Exception as exc:  # noqa: BLE001 - never show a partial or empty report as if it were the answer
        log.error("cts.report_failed", bank_id=ctx.bank_id, report=report_id, error=str(exc))
        raise _unavailable() from None
    rows = [[dict(r).get(f) for f, _ in report.columns] for r in found]
    return report, rows, date_from, date_to


@router_v1.get("", response_model=ReportListResponse)
async def list_reports(ctx: UserContext = Depends(get_current_user_context)) -> ReportListResponse:
    return ReportListResponse(reports=[_summary(r) for r in await _reports(ctx)])


@router_v1.get("/{report_id}", response_model=ReportResponse)
async def get_report(
    report_id: str, request: Request, response: Response,
    date_from: Optional[dt.date] = None, date_to: Optional[dt.date] = None,
    pu: Optional[str] = None, branch: Optional[str] = None, smb: Optional[str] = None,
    person: Optional[str] = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=100), cursor: int = Query(0, ge=0),
    ctx: UserContext = Depends(get_current_user_context),
) -> ReportResponse:
    report, rows, start, end = await _run(request, ctx, report_id, date_from, date_to, pu, branch, smb, limit + 1, cursor,
                                          person)
    summary = _summary(report)
    response.headers["Cache-Control"] = "no-store"
    return ReportResponse(id=report.id, title=summary.title, columns=summary.columns, rows=rows[:limit],
                          date_from=start, date_to=end, by_user=report.by_user,
                          by_sub_member=report.by_sub_member and not rs.is_sub_member(ctx), next_cursor=str(cursor + limit) if len(rows) > limit else None)


@router_v1.get("/{report_id}/csv")
async def export_report(
    report_id: str, request: Request,
    date_from: Optional[dt.date] = None, date_to: Optional[dt.date] = None,
    pu: Optional[str] = None, branch: Optional[str] = None, smb: Optional[str] = None,
    person: Optional[str] = Query(None, max_length=100),
    ctx: UserContext = Depends(get_current_user_context),
) -> Response:
    report, rows, start, end = await _run(request, ctx, report_id, date_from, date_to, pu, branch, smb,
                                          _EXPORT_MAX_ROWS + 1, 0, person)
    immudb = getattr(request.app.state, "immudb_client", None)
    if immudb is None:
        raise _unavailable()
    truncated = len(rows) > _EXPORT_MAX_ROWS
    rows = rows[:_EXPORT_MAX_ROWS]
    try:
        event = AuditEvent(event_type=AuditEventType.CTS_REPORT_EXPORTED, bank_id=ctx.bank_id, payload={
            "report": report_id, "user_id": ctx.user_id, "role": ctx.role.value, "rows": len(rows),
            "date_from": start.isoformat(), "date_to": end.isoformat(), "pu": pu, "branch": branch, "smb": smb,
            "person": person})
        await asyncio.to_thread(immudb.write_event, event.to_record())
    except Exception as exc:  # noqa: BLE001
        log.error("cts.report_export_not_audited", bank_id=ctx.bank_id, error=type(exc).__name__)
        raise _unavailable() from None
    summary = _summary(report)
    text = rs.to_csv([c.label for c in summary.columns], rows, not_recorded=get_message("API_REPORT_NOT_RECORDED"))
    return Response("﻿" + text, media_type="text/csv; charset=utf-8", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{report_id}_{start}_{end}.csv"',
        "X-Report-Truncated": "true" if truncated else "false"})
