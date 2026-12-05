"""
Activity — 1 route. The browser reports what only it can see.

  POST /v1/activity/page    a page entered or left, or a file the browser saved
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from shared.audit import user_activity
from shared.messages import get_message

router_v1 = APIRouter(prefix="/v1/activity", tags=["Activity v1"])

_KINDS = {"ENTER": "PAGE_ENTER", "LEAVE": "PAGE_LEAVE", "FILE": "FILE_SAVED"}


class PageActivityRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    event: Literal["ENTER", "LEAVE", "FILE"]
    visit_id: str = Field(min_length=1, max_length=64)
    page: str = Field(min_length=1, max_length=200, pattern=r"^/")
    file_name: Optional[str] = Field(default=None, max_length=200)


@router_v1.post("/page", status_code=204)
async def record_page_activity(body: PageActivityRequest, request: Request) -> Response:
    claims = getattr(request.state, "user", None)
    if claims is None or not getattr(claims, "mfa_authenticated", False):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=get_message("AUTH_INSUFFICIENT_ROLE"))
    await user_activity.record(
        getattr(request.app.state, "db_pool_cts", None), bank_id=claims.bank_id, user_id=claims.user_id,
        role=claims.role, session_id=claims.session_id, kind=_KINDS[body.event], visit_id=body.visit_id,
        page=body.page.split("?")[0],      # a query string can carry search text or numbers
        detail={"file": body.file_name} if body.file_name else None)
    return Response(status_code=204)
