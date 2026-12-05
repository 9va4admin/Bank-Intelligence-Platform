"""The record of what signed-in users did: pages entered and left, actions, downloads.

Append only (the database refuses changes, and deletion before 7 years). Recording never blocks the user's request."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

import structlog

from shared.audit import request_origin

log = structlog.get_logger()

_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# Traffic the browser sends by itself, and the recorder's own route.
_BACKGROUND = ("/v1/activity", "/v1/auth/refresh", "/v1/auth/login", "/v1/auth/mfa", "/v1/auth/logout")
_LONG_NUMBER = re.compile(r"(?<=/)\d{9,18}(?=/|$)")      # an account number must never be stored from an address


def kind_of(method: str, path: str, content_disposition: str) -> Optional[str]:
    if path.startswith(_BACKGROUND) or path.endswith("/heartbeat"):
        return None
    if "attachment" in (content_disposition or "").lower():
        return "DOWNLOAD"
    return "ACTION" if method in _UNSAFE else None


def safe_path(path: str) -> str:
    return _LONG_NUMBER.sub(lambda m: "****" + m.group(0)[-4:], path)[:300]


async def record(pool: Any, *, bank_id: str, user_id: str, role: str, session_id: str, kind: str, page: str,
                 method: str = "", status_code: Optional[int] = None, detail: Optional[dict] = None,
                 visit_id: Optional[str] = None) -> bool:
    if pool is None:
        return False
    ip_address, user_agent = request_origin.origin()
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO platform.user_activity (bank_id, user_id, role, session_id, kind, page, method, "
                "status_code, detail, ip_address, user_agent, visit_id) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10,$11,$12)",
                bank_id, user_id, role, session_id, kind, safe_path(page), method or None, status_code,
                json.dumps(detail) if detail else None, ip_address or None, user_agent or None, visit_id)
        return True
    except Exception as exc:  # noqa: BLE001 - losing a record must be loud, but must not stop the user's work
        log.error("user_activity.not_recorded", bank_id=bank_id, kind=kind, error=type(exc).__name__)
        return False
