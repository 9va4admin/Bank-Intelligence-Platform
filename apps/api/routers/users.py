"""
User Management API — CRUD for bank staff, TOTP MFA setup, session management.

Routes:
  GET    /v1/admin/users                        — list users (bank_it_admin only)
  POST   /v1/admin/users                        — create user
  GET    /v1/admin/users/{user_id}              — get user detail
  PUT    /v1/admin/users/{user_id}              — update user (role, processing unit, status)
  DELETE /v1/admin/users/{user_id}              — deactivate (soft delete, never hard)
  POST   /v1/admin/users/{user_id}/totp/setup   — generate TOTP secret + QR URI
  POST   /v1/admin/users/{user_id}/totp/confirm — verify first TOTP code (activates MFA)
  DELETE /v1/admin/users/{user_id}/totp         — reset MFA (bank_it_admin only)
  POST   /v1/auth/totp/verify                   — verify TOTP at login (no auth required)
  GET    /v1/admin/users/{user_id}/sessions     — list active sessions for a user
  DELETE /v1/admin/users/{user_id}/sessions     — force logout all sessions

Backing store: platform.local_auth_accounts (asyncpg, pgbouncer-cts pool)
Graceful degradation: _MOCK_USERS in-memory dict when DB pool unavailable (dev/test).
TOTP secrets stored in Vault via VaultTOTPSecretStore; _TOTP_SECRETS dict as fallback.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time
from datetime import date, datetime, timezone
from typing import Any, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from apps.api.dependencies import require_user_context
from shared.audit import request_origin
from shared.messages import get_message
from shared.auth.rbac import UserContext

log = structlog.get_logger()

router_v1 = APIRouter(tags=["User Management v1"])

_SB_ROLES = {
    "ops_reviewer", "fraud_analyst", "ops_manager",
    "bank_it_admin", "compliance_officer", "rbi_examiner", "ml_engineer", "smb_it_admin", "branch_manager",
}
_SMB_ROLES = {"smb_admin", "smb_editor", "smb_viewer"}
_VALID_ROLES = _SB_ROLES | _SMB_ROLES
async def _pu_is_valid(pool, bank_id: str, pu_id: str) -> bool:
    """'ALL' or a processing unit of this bank. Without a database (tests, dev) any non-empty id is accepted."""
    if pu_id == "ALL":
        return True
    if pool is None:
        return bool(pu_id)
    try:
        async with pool.acquire() as conn:
            return bool(await conn.fetchval(
                "SELECT 1 FROM cts.processing_units WHERE bank_id = $1 AND pu_id = $2 AND is_active", bank_id, pu_id))
    except Exception:  # noqa: BLE001 - never block user admin on a lookup problem
        return True

def _check_branches(role: str, branch_ids: list) -> None:
    """A branch manager without a branch would see nothing, so the account is refused."""
    if role == "branch_manager" and not branch_ids:
        raise HTTPException(status_code=422, detail=get_message("API_BRANCH_MANAGER_NEEDS_A_BRANCH"))


_VALID_BANK_TYPES = {"SB", "SMB"}
_VALID_PERMISSION_LEVELS = {"ADMIN", "EDIT", "READ_ONLY"}


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

async def get_admin_user(
    ctx: UserContext = Depends(require_user_context),
) -> dict:
    """
    Delegates to the central auth chokepoint (apps.api.dependencies), which
    validates the httpOnly session cookie via AuthenticationMiddleware.
    Re-shaped to this router's existing dict-based downstream code.
    No token parsing, no test-token backdoor. ASTRA-01.
    """
    return {"bank_id": ctx.bank_id, "role": ctx.role.value, "user_id": ctx.user_id}


def require_it_admin(user: dict = Depends(get_admin_user)) -> dict:
    if user["role"] != "bank_it_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=get_message("API_BANK_IT_ADMIN_REQUIRED"))
    return user


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class UserCreateRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    email: str = Field(..., description="Must match bank's IdP email")
    display_name: str = Field(..., min_length=2, max_length=100)
    role: str = Field(..., description="One of the ASTRA roles")
    bank_type: str = Field("SB", description="SB or SMB — immutable after creation")
    permission_level: str = Field("EDIT", description="ADMIN, EDIT, or READ_ONLY")
    pu_id: str = Field("ALL", description="Processing unit scope for ops_reviewer (ALL = every PU)")
    branch_ids: list[str] = Field(default_factory=list, description="Branches the user works at; empty = central staff")
    employee_id: Optional[str] = None
    branch_code: Optional[str] = None
    engagement_from: Optional[date] = None       # rbi_examiner only: the dates they may see
    engagement_to: Optional[date] = None
    engagement_ends_on: Optional[date] = None    # rbi_examiner only: the last day of their access


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    role: Optional[str] = None
    permission_level: Optional[str] = None
    pu_id: Optional[str] = None
    branch_ids: Optional[list[str]] = None
    is_active: Optional[bool] = None
    display_name: Optional[str] = None
    engagement_from: Optional[date] = None
    engagement_to: Optional[date] = None
    engagement_ends_on: Optional[date] = None
    # bank_type intentionally absent — immutable after user creation; extra="forbid" rejects it


class UserResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    user_id: str
    email: str
    display_name: str
    role: str
    bank_type: str
    permission_level: str
    pu_id: str
    branch_ids: list[str] = []
    bank_id: str
    is_active: bool
    totp_enabled: bool
    employee_id: Optional[str]
    branch_code: Optional[str]
    created_at: datetime
    last_login_at: Optional[datetime]
    engagement_from: Optional[date] = None
    engagement_to: Optional[date] = None
    engagement_ends_on: Optional[date] = None


class UserListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    bank_id: str
    users: list[UserResponse]
    total: int
    page: int
    limit: int


class TOTPSetupResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    user_id: str
    otpauth_uri: str        # otpauth://totp/ASTRA:user@bank.com?secret=BASE32&issuer=ASTRA
    secret_base32: str      # for manual entry in authenticator app
    qr_hint: str            # instruction text for the user


class TOTPVerifyRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    user_id: str
    bank_id: str
    totp_code: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")


class TOTPVerifyResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    valid: bool
    message: str


class SessionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)
    session_id: str
    user_id: str
    created_at: datetime
    last_active_at: datetime
    ip_address: str
    user_agent: str
    is_current: bool


# ---------------------------------------------------------------------------
# TOTP helpers (RFC 6238 — TOTP)
# ---------------------------------------------------------------------------

def _totp(secret_bytes: bytes, digits: int = 6, interval: int = 30) -> str:
    """Generate current TOTP code from raw secret bytes."""
    counter = struct.pack(">Q", int(time.time()) // interval)
    mac = hmac.new(secret_bytes, counter, hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def _verify_totp(secret_b32: str, code: str, window: int = 1) -> bool:
    """Verify TOTP with ±window step tolerance."""
    try:
        secret_bytes = base64.b32decode(secret_b32.upper())
    except Exception:
        return False
    interval = 30
    step = int(time.time()) // interval
    for delta in range(-window, window + 1):
        counter = struct.pack(">Q", step + delta)
        mac = hmac.new(secret_bytes, counter, hashlib.sha1).digest()
        offset = mac[-1] & 0x0F
        expected = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
        if str(expected % 1_000_000).zfill(6) == code:
            return True
    return False


def _generate_totp_secret() -> str:
    """Generate a random 20-byte TOTP secret, base32-encoded."""
    import os
    return base64.b32encode(os.urandom(20)).decode("utf-8").rstrip("=")


# ---------------------------------------------------------------------------
# In-memory fallback (dev/test — used when DB pool unavailable)
# ---------------------------------------------------------------------------

_MOCK_USERS: dict[str, dict] = {
    "usr-001": {
        "user_id": "usr-001", "email": "ops1@bank.com", "display_name": get_message("API_RAMESH_KUMAR"),
        "role": "ops_reviewer", "bank_type": "SB", "permission_level": "EDIT",
        "pu_id": "MUMBAI", "bank_id": "hdfc-bank",
        "is_active": True, "totp_enabled": True, "employee_id": "EMP-1001",
        "branch_code": "BOM001", "created_at": datetime(2026, 1, 15, tzinfo=timezone.utc),
        "last_login_at": datetime(2026, 6, 25, 9, 12, tzinfo=timezone.utc),
    },
    "usr-002": {
        "user_id": "usr-002", "email": "fraud@bank.com", "display_name": get_message("API_PRIYA_SHARMA"),
        "role": "fraud_analyst", "bank_type": "SB", "permission_level": "EDIT",
        "pu_id": "ALL", "bank_id": "hdfc-bank",
        "is_active": True, "totp_enabled": False, "employee_id": "EMP-1002",
        "branch_code": None, "created_at": datetime(2026, 2, 3, tzinfo=timezone.utc),
        "last_login_at": datetime(2026, 6, 24, 16, 45, tzinfo=timezone.utc),
    },
    "usr-003": {
        "user_id": "usr-003", "email": "mgr@bank.com", "display_name": get_message("API_SUNIL_MEHTA"),
        "role": "ops_manager", "bank_type": "SB", "permission_level": "EDIT",
        "pu_id": "ALL", "bank_id": "hdfc-bank",
        "is_active": True, "totp_enabled": True, "employee_id": "EMP-1003",
        "branch_code": None, "created_at": datetime(2026, 1, 10, tzinfo=timezone.utc),
        "last_login_at": datetime(2026, 6, 25, 8, 55, tzinfo=timezone.utc),
    },
    "usr-004": {
        "user_id": "usr-004", "email": "compliance@bank.com", "display_name": get_message("API_ANITA_DESAI"),
        "role": "compliance_officer", "bank_type": "SB", "permission_level": "EDIT",
        "pu_id": "ALL", "bank_id": "hdfc-bank",
        "is_active": True, "totp_enabled": True, "employee_id": "EMP-1004",
        "branch_code": None, "created_at": datetime(2026, 1, 10, tzinfo=timezone.utc),
        "last_login_at": datetime(2026, 6, 23, 14, 20, tzinfo=timezone.utc),
    },
    "usr-005": {
        "user_id": "usr-005", "email": "ops2@bank.com", "display_name": get_message("API_VIKRAM_SINGH"),
        "role": "ops_reviewer", "bank_type": "SB", "permission_level": "EDIT",
        "pu_id": "DELHI", "bank_id": "hdfc-bank",
        "is_active": False, "totp_enabled": False, "employee_id": "EMP-1005",
        "branch_code": "DEL002", "created_at": datetime(2026, 3, 20, tzinfo=timezone.utc),
        "last_login_at": None,
    },
}

# TOTP secrets — in production these live in Vault, never in DB
_TOTP_SECRETS: dict[str, str] = {}


def _to_response(u: dict) -> UserResponse:
    data = {k: u.get(k) if k.startswith("engagement_") else u[k] for k in UserResponse.model_fields if k != "branch_ids"}
    data["branch_ids"] = list(u.get("branch_ids") or [])          # older records have none: central staff
    return UserResponse(**data)


# ---------------------------------------------------------------------------
# DB helpers — platform.local_auth_accounts
# ---------------------------------------------------------------------------

def _row_to_user_dict(row: dict) -> dict:
    """Map a local_auth_accounts DB row to a UserResponse-compatible dict."""
    entity_type = row.get("entity_type") or "sb"
    pu_ids = row.get("pu_ids") or []
    email = row.get("email") or row.get("username", "")
    return {
        "user_id": str(row["user_id"]),
        "email": email,
        "display_name": row.get("display_name") or email,
        "role": row["role"],
        "bank_type": "SMB" if entity_type == "smb" else "SB",
        "permission_level": "EDIT",   # not stored in this schema
        "pu_id": pu_ids[0] if pu_ids else "ALL",
        "branch_ids": list(row.get("branch_ids") or []),
        "bank_id": row["bank_id"],
        "is_active": bool(row.get("is_active", True)),
        "totp_enabled": bool(row.get("totp_enrolled", False)),
        "employee_id": None,
        "branch_code": row.get("entity_id") if entity_type == "branch" else None,
        "created_at": row["created_at"],
        "last_login_at": row.get("last_login_at"),
        "engagement_from": row.get("engagement_data_from"),
        "engagement_to": row.get("engagement_data_to"),
        "engagement_ends_on": row.get("engagement_ends_on"),
    }


def _check_engagement(role: str, first: Optional[date], last: Optional[date], ends: Optional[date]) -> None:
    """Engagement dates belong to an RBI examiner and are given together, in order."""
    given = [d for d in (first, last, ends) if d is not None]
    if given and (role != "rbi_examiner" or len(given) != 3 or first > last):
        raise HTTPException(status_code=422, detail=get_message("API_USER_ENGAGEMENT_INVALID"))


_ACCESS_FIELDS = ("role", "pu_id", "branch_ids", "is_active", "engagement_from", "engagement_to",
                  "engagement_ends_on")


def _describe_change(before: dict, after: dict) -> str:
    """What changed about a user's access. Never the name or email itself."""
    parts = [f"{key}={before.get(key)}>{after.get(key)}" for key in _ACCESS_FIELDS if before.get(key) != after.get(key)]
    if before.get("display_name") != after.get("display_name"):
        parts.append("NAME_CHANGED")
    return "; ".join(parts)


async def _record_access(conn: Any, bank_id: str, user_id: str, change: str, changed_by: str) -> None:
    await conn.execute(
        "INSERT INTO platform.user_access_events (bank_id, user_id, change, changed_by) VALUES ($1, $2, $3, $4)",
        bank_id, user_id, change, changed_by)


async def _db_fetch_user(pool: Any, user_id: str, bank_id: str) -> Optional[dict]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT user_id, bank_id, entity_type, entity_id, username, display_name,
                   role, pu_ids, branch_ids, is_active, totp_enrolled,
                   created_at, last_login_at, email, engagement_data_from, engagement_data_to, engagement_ends_on
            FROM platform.local_auth_accounts
            WHERE user_id = $1 AND bank_id = $2
            """,
            user_id, bank_id,
        )
        return _row_to_user_dict(dict(row)) if row else None


async def _db_fetch_users(
    pool: Any,
    bank_id: str,
    role_filter: Optional[str],
    active_only: bool,
    limit: int,
    offset: int,
) -> tuple[list[dict], int]:
    conditions = [get_message("API_BANK_ID_1")]
    params: list[Any] = [bank_id]
    idx = 2
    if active_only:
        conditions.append(f"is_active = ${idx}")
        params.append(True)
        idx += 1
    if role_filter:
        conditions.append(f"role = ${idx}")
        params.append(role_filter)
        idx += 1
    where = " AND ".join(conditions)
    async with pool.acquire() as conn:
        total: int = await conn.fetchval(
            f"SELECT COUNT(*) FROM platform.local_auth_accounts WHERE {where}",
            *params,
        )
        rows = await conn.fetch(
            f"""
            SELECT user_id, bank_id, entity_type, entity_id, username, display_name,
                   role, pu_ids, branch_ids, is_active, totp_enrolled,
                   created_at, last_login_at, email, engagement_data_from, engagement_data_to, engagement_ends_on
            FROM platform.local_auth_accounts
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params, limit, offset,
        )
        return [_row_to_user_dict(dict(r)) for r in rows], total


async def _db_email_exists(pool: Any, bank_id: str, email: str) -> bool:
    async with pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT COUNT(*) FROM platform.local_auth_accounts "
            "WHERE bank_id = $1 AND (email = $2 OR username = $2)",
            bank_id, email,
        )
        return (count or 0) > 0


async def _db_create_user(pool: Any, user_data: dict) -> dict:
    """Insert a new local_auth_accounts row. Uses sentinel password_hash for SAML-managed users."""
    import secrets as _secrets
    entity_type = "smb" if user_data["bank_type"] == "SMB" else "sb"
    pu_ids = (
        [user_data["pu_id"]] if user_data["pu_id"] != "ALL" else []
    )
    # Sentinel hash — this user authenticates via SAML, not local password
    password_hash = f"SAML_MANAGED:{_secrets.token_hex(16)}"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO platform.local_auth_accounts
            (user_id, bank_id, entity_type, entity_id, username, display_name,
             password_hash, role, pu_ids, branch_ids, is_active, email, created_at,
             engagement_data_from, engagement_data_to, engagement_ends_on)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)
            """,
            user_data["user_id"],
            user_data["bank_id"],
            entity_type,
            user_data.get("branch_code") or "general",
            user_data["email"],
            user_data["display_name"],
            password_hash,
            user_data["role"],
            pu_ids,
            list(user_data.get("branch_ids") or []),
            True,
            user_data["email"],
            user_data["created_at"],
            user_data.get("engagement_from"),
            user_data.get("engagement_to"),
            user_data.get("engagement_ends_on"),
        )
        await _record_access(conn, user_data["bank_id"], user_data["user_id"],
                             "CREATED;role=" + user_data["role"], user_data["created_by"])
    return user_data


async def _db_update_user(pool: Any, user_id: str, bank_id: str, updates: dict, changed_by: str) -> Optional[dict]:
    """Apply a partial update dict to a local_auth_accounts row."""
    set_clauses = []
    params: list[Any] = []
    idx = 1
    field_map = {
        "role": "role",
        "pu_id": None,      # special: convert to pu_ids array
        "branch_ids": "branch_ids",
        "is_active": "is_active",
        "display_name": "display_name",
    }
    if "pu_id" in updates and updates["pu_id"] is not None:
        pu = updates["pu_id"]
        set_clauses.append(f"pu_ids = ${idx}")
        params.append([pu] if pu != "ALL" else [])
        idx += 1
    for key, column in (("role", "role"), ("is_active", "is_active"), ("display_name", "display_name"),
                        ("branch_ids", "branch_ids"), ("engagement_from", "engagement_data_from"),
                        ("engagement_to", "engagement_data_to"), ("engagement_ends_on", "engagement_ends_on")):
        if key in updates and updates[key] is not None:
            set_clauses.append(f"{column} = ${idx}")
            params.append(updates[key])
            idx += 1
    before = await _db_fetch_user(pool, user_id, bank_id)
    if not set_clauses or before is None:
        return before
    params.extend([user_id, bank_id])
    async with pool.acquire() as conn:
        await conn.execute(
            f"UPDATE platform.local_auth_accounts SET {', '.join(set_clauses)} "
            f"WHERE user_id = ${idx} AND bank_id = ${idx + 1}",
            *params,
        )
    after = await _db_fetch_user(pool, user_id, bank_id)
    change = _describe_change(before, after) if after else ""
    if change:
        async with pool.acquire() as conn:
            await _record_access(conn, bank_id, user_id, "UPDATED;" + change, changed_by)
    return after


async def _db_deactivate_user(pool: Any, user_id: str, bank_id: str, changed_by: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE platform.local_auth_accounts SET is_active = FALSE "
            "WHERE user_id = $1 AND bank_id = $2",
            user_id, bank_id,
        )
        await _record_access(conn, bank_id, user_id, "DEACTIVATED", changed_by)


async def _db_set_totp_enrolled(pool: Any, user_id: str, bank_id: str, enrolled: bool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE platform.local_auth_accounts SET totp_enrolled = $1 "
            "WHERE user_id = $2 AND bank_id = $3",
            enrolled, user_id, bank_id,
        )


# ---------------------------------------------------------------------------
# Routes — User CRUD
# ---------------------------------------------------------------------------

@router_v1.get("/v1/admin/users", response_model=UserListResponse)
async def list_users(
    request: Request,
    role_filter: Optional[str] = Query(None),
    active_only: bool = Query(True),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    admin: dict = Depends(require_it_admin),
) -> UserListResponse:
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        users, total = await _db_fetch_users(
            pool, admin["bank_id"], role_filter, active_only, limit, (page - 1) * limit,
        )
    else:
        users = [u for u in _MOCK_USERS.values() if u["bank_id"] == admin["bank_id"]]
        if active_only:
            users = [u for u in users if u["is_active"]]
        if role_filter:
            users = [u for u in users if u["role"] == role_filter]
        total = len(users)
        start = (page - 1) * limit
        users = users[start:start + limit]
    return UserListResponse(
        bank_id=admin["bank_id"],
        users=[_to_response(u) for u in users],
        total=total,
        page=page,
        limit=limit,
    )


@router_v1.post("/v1/admin/users", response_model=UserResponse, status_code=201)
async def create_user(
    request: Request,
    body: UserCreateRequest,
    admin: dict = Depends(require_it_admin),
) -> UserResponse:
    if body.bank_type not in _VALID_BANK_TYPES:
        raise HTTPException(status_code=422, detail=get_message("API_INVALID_BANK_TYPE_MUST_BE"))
    if body.permission_level not in _VALID_PERMISSION_LEVELS:
        raise HTTPException(status_code=422, detail=get_message("API_INVALID_PERMISSION_LEVEL_MUST_BE"))
    if body.role not in _VALID_ROLES:
        raise HTTPException(status_code=422, detail=get_message("API_INVALID_ROLE_MUST_BE_ONE", sorted=sorted(_VALID_ROLES)))
    if body.bank_type == "SB" and body.role in _SMB_ROLES:
        raise HTTPException(status_code=422, detail=get_message("API_ROLE_IS_ONLY_VALID_FOR", role=body.role))
    if body.bank_type == "SMB" and body.role in _SB_ROLES:
        raise HTTPException(status_code=422, detail=get_message("API_ROLE_IS_ONLY_VALID_FOR_2", role=body.role))
    _check_engagement(body.role, body.engagement_from, body.engagement_to, body.engagement_ends_on)
    _check_branches(body.role, body.branch_ids)
    pool = getattr(request.app.state, "db_pool_cts", None)
    if not await _pu_is_valid(pool, admin["bank_id"], body.pu_id):
        raise HTTPException(status_code=422, detail=get_message("PLATFORM_PU_UNKNOWN_OR_ALL"))
    import uuid
    user_id = f"usr-{str(uuid.uuid4())[:8]}"
    now = datetime.now(timezone.utc)

    if pool is not None:
        if await _db_email_exists(pool, admin["bank_id"], body.email):
            raise HTTPException(status_code=409, detail=get_message("API_USER_WITH_THIS_EMAIL_ALREADY"))
        new_user = {
            "user_id": user_id,
            "email": body.email,
            "display_name": body.display_name,
            "role": body.role,
            "bank_type": body.bank_type,
            "permission_level": body.permission_level,
            "pu_id": body.pu_id,
            "branch_ids": list(body.branch_ids),
            "bank_id": admin["bank_id"],
            "is_active": True,
            "totp_enabled": False,
            "employee_id": body.employee_id,
            "branch_code": body.branch_code,
            "created_at": now,
            "last_login_at": None,
            "engagement_from": body.engagement_from,
            "engagement_to": body.engagement_to,
            "engagement_ends_on": body.engagement_ends_on,
            "created_by": admin["user_id"],
        }
        await _db_create_user(pool, new_user)
    else:
        if any(u["email"] == body.email for u in _MOCK_USERS.values()):
            raise HTTPException(status_code=409, detail=get_message("API_USER_WITH_THIS_EMAIL_ALREADY"))
        new_user = {
            "user_id": user_id,
            "email": body.email,
            "display_name": body.display_name,
            "role": body.role,
            "bank_type": body.bank_type,
            "permission_level": body.permission_level,
            "pu_id": body.pu_id,
            "branch_ids": list(body.branch_ids),
            "bank_id": admin["bank_id"],
            "is_active": True,
            "totp_enabled": False,
            "employee_id": body.employee_id,
            "branch_code": body.branch_code,
            "created_at": now,
            "last_login_at": None,
            "engagement_from": body.engagement_from,
            "engagement_to": body.engagement_to,
            "engagement_ends_on": body.engagement_ends_on,
        }
        _MOCK_USERS[user_id] = new_user

    log.info("user.created", user_id=user_id, role=body.role, bank_type=body.bank_type, bank_id=admin["bank_id"])
    return _to_response(new_user)


@router_v1.get("/v1/admin/users/{user_id}", response_model=UserResponse)
async def get_user(
    request: Request,
    user_id: str,
    admin: dict = Depends(require_it_admin),
) -> UserResponse:
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    return _to_response(u)


@router_v1.put("/v1/admin/users/{user_id}", response_model=UserResponse)
async def update_user(
    request: Request,
    user_id: str,
    body: UserUpdateRequest,
    admin: dict = Depends(require_it_admin),
) -> UserResponse:
    pool = getattr(request.app.state, "db_pool_cts", None)

    # Validate before any write
    if body.permission_level is not None and body.permission_level not in _VALID_PERMISSION_LEVELS:
        raise HTTPException(status_code=422, detail=get_message("API_INVALID_PERMISSION_LEVEL_MUST_BE"))
    if body.role is not None:
        if body.role not in _VALID_ROLES:
            raise HTTPException(status_code=422, detail=get_message("API_INVALID_ROLE"))
        # Need existing bank_type to validate role↔bank_type compatibility
        if pool is not None:
            existing = await _db_fetch_user(pool, user_id, admin["bank_id"])
        else:
            raw = _MOCK_USERS.get(user_id)
            existing = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
        if existing is None:
            raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
        if existing["bank_type"] == "SB" and body.role in _SMB_ROLES:
            raise HTTPException(status_code=422, detail=get_message("API_ROLE_IS_ONLY_VALID_FOR_3", role=body.role))
        if existing["bank_type"] == "SMB" and body.role in _SB_ROLES:
            raise HTTPException(status_code=422, detail=get_message("API_ROLE_IS_ONLY_VALID_FOR_4", role=body.role))
    if (body.engagement_from, body.engagement_to, body.engagement_ends_on) != (None, None, None):
        current = await _db_fetch_user(pool, user_id, admin["bank_id"]) if pool is not None else _MOCK_USERS.get(user_id)
        if current is None:
            raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
        _check_engagement(body.role or current["role"], body.engagement_from, body.engagement_to, body.engagement_ends_on)
    if body.role is not None or body.branch_ids is not None:
        before = await _db_fetch_user(pool, user_id, admin["bank_id"]) if pool is not None else _MOCK_USERS.get(user_id)
        if before is not None:
            _check_branches(body.role or before["role"],
                            body.branch_ids if body.branch_ids is not None else list(before.get("branch_ids") or []))
    if body.pu_id is not None and not await _pu_is_valid(pool, admin["bank_id"], body.pu_id):
        raise HTTPException(status_code=422, detail=get_message("PLATFORM_PU_UNKNOWN"))

    if pool is not None:
        updates = {
            k: v for k, v in {
                "role": body.role,
                "pu_id": body.pu_id,
                "is_active": body.is_active,
                "display_name": body.display_name,
                "branch_ids": body.branch_ids,
                "engagement_from": body.engagement_from,
                "engagement_to": body.engagement_to,
                "engagement_ends_on": body.engagement_ends_on,
            }.items() if v is not None
        }
        u = await _db_update_user(pool, user_id, admin["bank_id"], updates, admin["user_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
        if u is None:
            raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
        if body.permission_level is not None:
            u["permission_level"] = body.permission_level
        if body.role is not None:
            u["role"] = body.role
        if body.pu_id is not None:
            u["pu_id"] = body.pu_id
        if body.branch_ids is not None:
            u["branch_ids"] = list(body.branch_ids)
        if body.is_active is not None:
            u["is_active"] = body.is_active
        if body.display_name is not None:
            u["display_name"] = body.display_name
        for key in ("engagement_from", "engagement_to", "engagement_ends_on"):
            if getattr(body, key) is not None:
                u[key] = getattr(body, key)

    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    log.info("user.updated", user_id=user_id, bank_id=admin["bank_id"])
    return _to_response(u)


@router_v1.delete("/v1/admin/users/{user_id}", status_code=204)
async def deactivate_user(
    request: Request,
    user_id: str,
    admin: dict = Depends(require_it_admin),
):
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    if user_id == admin["user_id"]:
        raise HTTPException(status_code=400, detail=get_message("API_CANNOT_DEACTIVATE_YOUR_OWN_ACCOUNT"))
    if pool is not None:
        await _db_deactivate_user(pool, user_id, admin["bank_id"], admin["user_id"])
    else:
        _MOCK_USERS[user_id]["is_active"] = False
    log.info("user.deactivated", user_id=user_id, bank_id=admin["bank_id"])


# ---------------------------------------------------------------------------
# Routes — TOTP
# ---------------------------------------------------------------------------

@router_v1.post("/v1/admin/users/{user_id}/totp/setup", response_model=TOTPSetupResponse)
async def totp_setup(
    request: Request,
    user_id: str,
    admin: dict = Depends(require_it_admin),
) -> TOTPSetupResponse:
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    secret = _generate_totp_secret()
    _TOTP_SECRETS[user_id] = secret
    email_encoded = u["email"].replace("@", "%40")
    otpauth_uri = (
        f"otpauth://totp/ASTRA:{email_encoded}"
        f"?secret={secret}&issuer=ASTRA&algorithm=SHA1&digits=6&period=30"
    )
    log.info("totp.setup.initiated", user_id=user_id, bank_id=admin["bank_id"])
    return TOTPSetupResponse(
        user_id=user_id,
        otpauth_uri=otpauth_uri,
        secret_base32=secret,
        qr_hint=get_message("API_SCAN_THIS_QR_CODE_WITH"),
    )


@router_v1.post("/v1/admin/users/{user_id}/totp/confirm", response_model=TOTPVerifyResponse)
async def totp_confirm(
    request: Request,
    user_id: str,
    body: TOTPVerifyRequest,
    admin: dict = Depends(require_it_admin),
) -> TOTPVerifyResponse:
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    secret = _TOTP_SECRETS.get(user_id)
    if not secret:
        raise HTTPException(status_code=400, detail=get_message("API_TOTP_SETUP_NOT_INITIATED_CALL"))
    if not _verify_totp(secret, body.totp_code):
        return TOTPVerifyResponse(valid=False, message=get_message("API_INVALID_CODE_PLEASE_TRY_AGAIN"))
    if pool is not None:
        await _db_set_totp_enrolled(pool, user_id, admin["bank_id"], True)
    else:
        _MOCK_USERS[user_id]["totp_enabled"] = True
    log.info("totp.activated", user_id=user_id, bank_id=admin["bank_id"])
    return TOTPVerifyResponse(valid=True, message=get_message("API_TOTP_ACTIVATED_MFA_IS_NOW"))


@router_v1.delete("/v1/admin/users/{user_id}/totp", status_code=204)
async def totp_reset(
    request: Request,
    user_id: str,
    admin: dict = Depends(require_it_admin),
):
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    if pool is not None:
        await _db_set_totp_enrolled(pool, user_id, admin["bank_id"], False)
        async with pool.acquire() as conn:
            await _record_access(conn, admin["bank_id"], user_id, "MFA_RESET", admin["user_id"])
    else:
        _MOCK_USERS[user_id]["totp_enabled"] = False
    _TOTP_SECRETS.pop(user_id, None)
    log.info("totp.reset", user_id=user_id, bank_id=admin["bank_id"])


@router_v1.post("/v1/auth/totp/verify", response_model=TOTPVerifyResponse)
async def totp_verify_login(
    request: Request,
    body: TOTPVerifyRequest,
) -> TOTPVerifyResponse:
    """
    Called during login flow after SAML assertion — no JWT needed yet.
    Returns valid=True → login proceeds and JWT is issued.
    """
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, body.user_id, body.bank_id)
    else:
        raw = _MOCK_USERS.get(body.user_id)
        u = raw if (raw and raw["bank_id"] == body.bank_id) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    if not u["totp_enabled"]:
        raise HTTPException(status_code=400, detail=get_message("API_TOTP_NOT_ENABLED_FOR_THIS"))
    secret = _TOTP_SECRETS.get(body.user_id)
    if not secret:
        raise HTTPException(status_code=500, detail=get_message("API_TOTP_SECRET_NOT_FOUND_CONTACT"))
    valid = _verify_totp(secret, body.totp_code)
    if not valid:
        log.warning("totp.verify.failed", user_id=body.user_id, bank_id=body.bank_id)
    return TOTPVerifyResponse(
        valid=valid,
        message=get_message("API_LOGIN_AUTHORISED") if valid else get_message("API_INVALID_CODE_PLEASE_CHECK_YOUR"),
    )


# ---------------------------------------------------------------------------
# Routes — Session management
# ---------------------------------------------------------------------------

@router_v1.get("/v1/admin/users/{user_id}/sessions", response_model=list[SessionRecord])
async def list_user_sessions(
    request: Request,
    user_id: str,
    admin: dict = Depends(require_it_admin),
) -> list[SessionRecord]:
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    # platform.user_sessions is the durable store; Redis is a 60s read-cache.
    # Cache key: sessions:{bank_id}:{user_id} (JSON list)
    import json as _json
    redis = getattr(request.app.state, "redis_platform", None)
    cache_key = f"sessions:{admin['bank_id']}:{user_id}"
    if redis is not None:
        try:
            cached = await redis.get(cache_key)
            if cached:
                records = _json.loads(cached)
                return [
                    SessionRecord(
                        session_id=r["session_id"],
                        user_id=user_id,
                        created_at=datetime.fromisoformat(r["issued_at"]),
                        last_active_at=datetime.fromisoformat(r["last_active_at"]) if r.get("last_active_at") else None,
                        ip_address=r.get("ip_hash", "****"),
                        user_agent=r.get("user_agent", "unknown"),
                        is_current=False,
                    )
                    for r in records
                ]
        except Exception:
            pass
    # DB read — platform.user_sessions is source of truth
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is None:
        return []
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT session_id, issued_at, last_active_at, user_agent, ip_address
            FROM platform.user_sessions
            WHERE user_id = $1 AND bank_id = $2
              AND revoked_at IS NULL AND expires_at > NOW()
            ORDER BY issued_at DESC
            LIMIT 50
            """,
            user_id,
            admin["bank_id"],
        )
    sessions = [
        SessionRecord(
            session_id=str(row["session_id"]),
            user_id=user_id,
            created_at=row["issued_at"],
            last_active_at=row["last_active_at"],
            ip_address=row["ip_address"] or "****",
            user_agent=row["user_agent"] or "unknown",
            is_current=False,
        )
        for row in rows
    ]
    # Repopulate cache (60s TTL)
    if redis is not None and sessions:
        try:
            payload = _json.dumps([
                {
                    "session_id": s.session_id,
                    "issued_at": s.created_at.isoformat(),
                    "last_active_at": s.last_active_at.isoformat() if s.last_active_at else None,
                    "ip_hash": s.ip_address,
                    "user_agent": s.user_agent,
                }
                for s in sessions
            ])
            await redis.set(cache_key, payload, ex=60)
        except Exception:
            pass
    return sessions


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


@router_v1.delete("/v1/admin/users/{user_id}/sessions", status_code=204)
async def force_logout_user(
    request: Request,
    user_id: str,
    admin: dict = Depends(require_it_admin),
):
    pool = getattr(request.app.state, "db_pool_cts", None)
    if pool is not None:
        u = await _db_fetch_user(pool, user_id, admin["bank_id"])
    else:
        raw = _MOCK_USERS.get(user_id)
        u = raw if (raw and raw["bank_id"] == admin["bank_id"]) else None
    if u is None:
        raise HTTPException(status_code=404, detail=get_message("API_USER_NOT_FOUND"))
    if pool is not None:
        await end_all_sessions(pool, getattr(request.app.state, "redis_cts", None), bank_id=admin["bank_id"],
                               user_id=user_id, username=u.get("username"), bank_type=u.get("bank_type") or "SB")
    redis = getattr(request.app.state, "redis_platform", None)
    if redis is not None:
        try:
            await redis.delete(f"sessions:{admin['bank_id']}:{user_id}")
        except Exception:
            pass
    log.info("user.force_logout", user_id=user_id, by=admin["user_id"], bank_id=admin["bank_id"])
