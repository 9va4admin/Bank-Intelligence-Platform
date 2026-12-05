"""Ending a user's sessions so that they really are signed out."""
from __future__ import annotations

import time
from typing import Any, Optional

import structlog

from shared.audit import request_origin

log = structlog.get_logger()


async def end_all_sessions(pool: Any, store: Any, *, bank_id: str, user_id: str, username: Optional[str],
                           bank_type: str) -> int:
    """Ends every live session of a user. The sign-in check reads the revocation list, not user_sessions, so each
    session has to be written there as well - marking user_sessions alone left the user signed in."""
    ip_address, user_agent = request_origin.origin()
    async with pool.acquire() as conn:
        ended = await conn.fetch(
            "UPDATE platform.user_sessions SET revoked_at = NOW(), revoke_reason = 'ADMIN_REVOKE' "
            "WHERE user_id = $1 AND bank_id = $2 AND revoked_at IS NULL AND expires_at > NOW() "
            "RETURNING session_id, expires_at", user_id, bank_id)
        for row in ended:
            await conn.execute(
                "INSERT INTO cts.revoked_sessions (session_id, bank_id, user_id, revoked_at, expires_at) "
                "VALUES ($1, $2, $3, now(), $4) ON CONFLICT (session_id) DO NOTHING",
                row["session_id"], bank_id, user_id, row["expires_at"])
        if ended:
            await conn.execute(
                "INSERT INTO platform.login_events (bank_id, bank_type, user_id, username, event_type, ip_address, "
                "user_agent) VALUES ($1, $2, $3, $4, 'FORCE_LOGOUT', $5, $6)",
                bank_id, bank_type, user_id, username, ip_address or None, user_agent or None)
    if store is not None:
        for row in ended:
            try:
                ttl = max(1, int(row["expires_at"].timestamp() - time.time()))
                await store.setex(f"revoked:session:{row['session_id']}", ttl, "1")
            except Exception as exc:  # noqa: BLE001
                log.error("user.force_logout.redis_failed", user_id=user_id, error=type(exc).__name__)
    return len(ended)
