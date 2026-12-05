"""Accounts: create, reset the password, activate, deactivate, history.

Errors are raised as HTTPException so that every route answers the same way."""
from __future__ import annotations

import uuid
from typing import Any, Awaitable, Callable

import structlog
from argon2 import PasswordHasher
from fastapi import HTTPException

from shared.messages import get_message
from shared.user_management import policy
from shared.user_management.sessions import end_all_sessions

log = structlog.get_logger()
_hasher = PasswordHasher()
Sender = Callable[[str, str, int], Awaitable[None]]


async def record_access(conn: Any, bank_id: str, user_id: str, change: str, changed_by: str) -> None:
    await conn.execute(
        "INSERT INTO platform.user_access_events (bank_id, user_id, change, changed_by) VALUES ($1, $2, $3, $4)",
        bank_id, user_id, change, changed_by)


def require_allowed_email(email: str, domains: list) -> None:
    if not domains:
        raise HTTPException(422, detail=get_message("API_USER_NO_ALLOWED_DOMAINS"))
    if not policy.email_allowed(email, domains):
        raise HTTPException(422, detail=get_message("API_USER_DOMAIN_NOT_ALLOWED"))


async def _deliver(send: Sender, email: str, password: str, valid_hours: int, user_id: str) -> bool:
    try:
        await send(email, password, valid_hours)
        return True
    except Exception as exc:  # noqa: BLE001 - type only: the message could carry the password
        log.error("user.first_password_not_sent", user_id=user_id, error=type(exc).__name__)
        return False


async def create_account(pool: Any, user: dict, *, domains: list, valid_hours: int, send: Sender,
                         created_by: str) -> tuple:
    """Returns (user_id, whether the email with the temporary password went out)."""
    email = user["email"].strip().lower()
    require_allowed_email(email, domains)
    password = policy.temporary_password()
    user_id = f"usr-{uuid.uuid4().hex[:12]}"
    smb = user["bank_type"] == "SMB"
    async with pool.acquire() as conn:
        if await conn.fetchval("SELECT 1 FROM platform.local_auth_accounts WHERE bank_id = $1 AND lower(username) = $2",
                               user["bank_id"], email):
            raise HTTPException(409, detail=get_message("API_USER_WITH_THIS_EMAIL_ALREADY"))
        await conn.execute(
            "INSERT INTO platform.local_auth_accounts (user_id, bank_id, entity_type, entity_id, username, "
            "display_name, password_hash, role, permission_level, bank_type, pu_ids, branch_ids, is_active, email, "
            "totp_enrolled, must_change_password, password_expires_at, engagement_data_from, engagement_data_to, "
            "engagement_ends_on) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, TRUE, $5, FALSE, TRUE, "
            "now() + make_interval(hours => $13), $14, $15, $16)",
            user_id, user["bank_id"], "smb" if smb else "sb", user.get("branch_code") or "general", email,
            user["display_name"], _hasher.hash(password), user["role"], user["permission_level"],
            user["bank_type"], [] if user["pu_id"] in ("ALL", "") else [user["pu_id"]],
            list(user.get("branch_ids") or []), valid_hours, user.get("engagement_from"),
            user.get("engagement_to"), user.get("engagement_ends_on"))
        await record_access(conn, user["bank_id"], user_id, "CREATED;role=" + user["role"], created_by)
    return user_id, await _deliver(send, email, password, valid_hours, user_id)


async def _account(conn: Any, bank_id: str, user_id: str) -> Any:
    row = await conn.fetchrow(
        "SELECT username, email, bank_type, is_active FROM platform.local_auth_accounts "
        "WHERE bank_id = $1 AND user_id = $2", bank_id, user_id)
    if row is None:
        raise HTTPException(404, detail=get_message("API_USER_NOT_FOUND"))
    return row


async def reset_password(pool: Any, store: Any, *, bank_id: str, user_id: str, domains: list, valid_hours: int,
                         send: Sender, reset_by: str) -> bool:
    """A new temporary password by email; the account is unlocked and signed out everywhere."""
    async with pool.acquire() as conn:
        row = await _account(conn, bank_id, user_id)
        email = (row["email"] or row["username"]).strip().lower()
        require_allowed_email(email, domains)
        password = policy.temporary_password()
        await conn.execute(
            "UPDATE platform.local_auth_accounts SET password_hash = $3, must_change_password = TRUE, "
            "password_expires_at = now() + make_interval(hours => $4), failed_attempts = 0, locked_until = NULL "
            "WHERE bank_id = $1 AND user_id = $2", bank_id, user_id, _hasher.hash(password), valid_hours)
        await record_access(conn, bank_id, user_id, "PASSWORD_RESET", reset_by)
    await end_all_sessions(pool, store, bank_id=bank_id, user_id=user_id, username=row["username"],
                           bank_type=row["bank_type"])
    return await _deliver(send, email, password, valid_hours, user_id)


async def set_active(pool: Any, store: Any, *, bank_id: str, user_id: str, active: bool, changed_by: str) -> None:
    """Deactivating signs the user out everywhere; activating clears a lock left by wrong passwords."""
    if user_id == changed_by and not active:
        raise HTTPException(400, detail=get_message("API_CANNOT_DEACTIVATE_YOUR_OWN_ACCOUNT"))
    async with pool.acquire() as conn:
        row = await _account(conn, bank_id, user_id)
        await conn.execute(
            "UPDATE platform.local_auth_accounts SET is_active = $3, failed_attempts = 0, locked_until = NULL "
            "WHERE bank_id = $1 AND user_id = $2", bank_id, user_id, active)
        await record_access(conn, bank_id, user_id, "ACTIVATED" if active else "DEACTIVATED", changed_by)
    if not active:
        await end_all_sessions(pool, store, bank_id=bank_id, user_id=user_id, username=row["username"],
                               bank_type=row["bank_type"])


async def history(pool: Any, *, bank_id: str, user_id: str, limit: int = 100) -> list:
    """Access changes and sign-in events of one user, newest first."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT changed_at AS at, change AS what, changed_by AS by_user, NULL::text AS ip_address "
            "FROM platform.user_access_events WHERE bank_id = $1 AND user_id = $2 "
            "UNION ALL SELECT occurred_at, event_type, NULL::text, ip_address FROM platform.login_events "
            "WHERE bank_id = $1 AND user_id = $2 ORDER BY 1 DESC LIMIT $3", bank_id, user_id, limit)
    return [{"at": r["at"], "what": r["what"], "by": r["by_user"], "ip_address": r["ip_address"]} for r in rows]
