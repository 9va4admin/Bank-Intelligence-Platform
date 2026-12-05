"""Where the current request came from, for the records that need it (sign-in, activity)."""
from contextvars import ContextVar
from typing import Any

_ORIGIN: ContextVar[tuple] = ContextVar("astra_request_origin", default=("", ""))


def set_origin(ip_address: str, user_agent: str) -> None:
    _ORIGIN.set((ip_address, (user_agent or "")[:400]))


def origin() -> tuple:
    """(ip_address, user_agent); empty strings when unknown."""
    return _ORIGIN.get()


def client_ip(request: Any, trusted_hops: int = 0) -> str:
    """The caller's address. X-Forwarded-For can be typed by anyone, so it is read only for the number of proxies this
    deployment says stand in front of the API (platform value network.trusted_proxy_hops)."""
    peer = request.client.host if request.client else ""
    if trusted_hops > 0:
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= trusted_hops:
            return chain[-trusted_hops]
    return peer
