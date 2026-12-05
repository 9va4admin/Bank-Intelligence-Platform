"""Notes where each request came from, and records the actions and downloads of signed-in users."""
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from shared.audit import request_origin, user_activity
from shared.config.config_service import config_service


def _trusted_hops() -> int:
    try:
        return int(config_service.get_platform("network.trusted_proxy_hops") or 0)
    except Exception:  # noqa: BLE001 - not configured: believe only the connecting address
        return 0


class ActivityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_origin.set_origin(request_origin.client_ip(request, _trusted_hops()),
                                  request.headers.get("user-agent", ""))
        response = await call_next(request)
        claims = getattr(request.state, "user", None)
        if claims is None or not getattr(claims, "mfa_authenticated", False):
            return response
        disposition = response.headers.get("content-disposition", "")
        kind = user_activity.kind_of(request.method, request.url.path, disposition)
        if kind:
            filename = disposition.partition("filename=")[2].strip('"; ') if kind == "DOWNLOAD" else ""
            await user_activity.record(
                getattr(request.app.state, "db_pool_cts", None), bank_id=claims.bank_id, user_id=claims.user_id,
                role=claims.role, session_id=claims.session_id, kind=kind, page=request.url.path,
                method=request.method, status_code=response.status_code,
                detail={"file": filename} if filename else None)
        return response
