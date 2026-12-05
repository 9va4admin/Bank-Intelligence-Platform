"""Local authentication router — password + mandatory TOTP MFA, httpOnly cookie.

Flow (mandatory MFA, no backup codes):
  POST /v1/auth/login                 password -> half-session cookie + outcome
  POST /v1/auth/mfa/verify            enrolled: TOTP code -> full-session cookie
  POST /v1/auth/mfa/enrol/begin       first login: QR secret + otpauth URI
  POST /v1/auth/mfa/enrol/confirm     first login: first TOTP code -> full session
  POST /v1/auth/logout                clear cookie
  POST /v1/auth/refresh               full session -> re-issued (sliding expiry)
  GET  /v1/auth/session               who am I (full session only)

The session token rides in a Secure, HttpOnly, SameSite=Strict cookie so an
injected script can never read it. The bound CSRF token is returned in the body;
the client echoes it as X-CSRF-Token on state-changing calls. CSRF *enforcement*
on the authenticated app surface is done by the auth middleware; the auth
bootstrap routes here are CSRF-exempt (they are protected by SameSite=Strict).

Business logic lives in shared.auth.auth_service (api.md: routers stay thin).
"""
from __future__ import annotations

import time
from typing import Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

import os as _os

from shared.auth.auth_service import AuthService, LoginOutcome
from shared.auth.exceptions import (
    AccountLockedError,
    AuthenticationError,
    InvalidSessionError,
    MFANotEnrolledError,
    SessionExpiredError,
)
from shared.auth.session_token import IssuedSession, SessionClaims, SessionTokenService
from shared.config.config_service import config_service
from shared.messages import get_message

log = structlog.get_logger()

router_v1 = APIRouter(prefix="/v1/auth", tags=["Auth v1"])

_COOKIE = "astra_session"


# --------------------------------------------------------------------------- #
# Dependencies (overridden in tests; wired from app.state in production)
# --------------------------------------------------------------------------- #

def get_session_service(request: Request) -> SessionTokenService:
    svc = getattr(request.app.state, "session_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail=get_message("API_AUTHENTICATION_NOT_CONFIGURED"))
    return svc


def get_auth_service(request: Request) -> AuthService:
    svc = getattr(request.app.state, "auth_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail=get_message("API_AUTHENTICATION_NOT_CONFIGURED"))
    return svc


def get_redis(request: Request):
    """Returns redis_cts from app.state; may be None if Redis is unavailable."""
    return getattr(request.app.state, "redis_cts", None)


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

class LoginRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    username: str = Field(..., min_length=1, max_length=256)
    password: str = Field(..., min_length=1, max_length=1024)
    bank_id: str = Field(default="", max_length=128)   # used by platform_admin to adopt target bank
    entity_type: str = Field(default="sb", pattern=r"^(sb|smb|branch|pu)$")


class LoginResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    outcome: str                 # MFA_REQUIRED | MFA_ENROLLMENT_REQUIRED
    requires: str                # "mfa_code" | "mfa_enrollment"
    csrf_token: str


class CodeRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str = Field(..., min_length=6, max_length=10)


class AuthOkResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: str
    csrf_token: str


class EnrollBeginResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    secret: str
    otpauth_uri: str


class LogoutResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: str


class SessionResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    user_id: str
    username: str
    bank_id: str
    bank_type: str
    role: str
    permission_level: str
    pu_ids: list[str]
    mfa_authenticated: bool


# --------------------------------------------------------------------------- #
# Cookie helpers
# --------------------------------------------------------------------------- #

_SECURE_COOKIE = _os.environ.get("ASTRA_ENV", "production") != "development"


def _set_session_cookie(response: Response, issued: IssuedSession) -> None:
    response.set_cookie(
        key=_COOKIE,
        value=issued.token,
        max_age=max(1, int(issued.expires_at - time.time())),
        httponly=True,
        secure=_SECURE_COOKIE,
        samesite="strict",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    # Match the attributes the cookie was set with so every browser clears it.
    response.delete_cookie(key=_COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def _claims_from_cookie(
    request: Request,
    session_service: SessionTokenService,
    *,
    require_mfa: bool,
) -> SessionClaims:
    token = request.cookies.get(_COOKIE)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_NOT_AUTHENTICATED"))
    try:
        claims = session_service.validate(token)
    except SessionExpiredError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_SESSION_EXPIRED"))
    except InvalidSessionError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_SESSION"))
    if require_mfa and not claims.mfa_authenticated:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_MFA_REQUIRED"))
    return claims


async def _is_revoked(request: Request, session_id: str) -> bool:
    """Redis first, the database when Redis is missing or failing. If a store that is configured cannot answer, do not renew."""
    redis = getattr(request.app.state, "redis_cts", None)
    if redis is not None:
        try:
            return bool(await redis.exists(f"revoked:session:{session_id}"))
        except Exception as exc:
            log.warning("auth.revocation_check_redis_failed", error=str(exc))
    db = getattr(request.app.state, "db_pool_cts", None)
    if db is not None:
        try:
            row = await db.fetchrow("SELECT 1 FROM cts.revoked_sessions WHERE session_id = $1 AND expires_at > now()", session_id)
            return row is not None
        except Exception as exc:
            log.warning("auth.revocation_check_db_failed", error=str(exc))
            return True
    return redis is not None


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def next_step(outcome: LoginOutcome) -> str:
    if outcome == LoginOutcome.PASSWORD_CHANGE_REQUIRED:
        return "password_change"
    return "mfa_code" if outcome == LoginOutcome.MFA_REQUIRED else "mfa_enrollment"


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    current_password: str = Field(..., min_length=1, max_length=1024)
    new_password: str = Field(..., min_length=1, max_length=1024)


class PasswordChangeResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    requires: str                # "mfa_code" | "mfa_enrollment"


_PASSWORD_PROBLEMS = {"LENGTH": "API_PASSWORD_TOO_SHORT", "SAME_AS_OLD": "API_PASSWORD_SAME_AS_OLD",
                      "CONTAINS_NAME": "API_PASSWORD_CONTAINS_NAME", "TOO_SIMPLE": "API_PASSWORD_TOO_SIMPLE"}


async def _password_min_length() -> int:
    try:
        return max(8, int(await config_service.get("auth.password_min_length")))
    except Exception:  # noqa: BLE001 - not configured
        return 12


@router_v1.post("/password/change", response_model=PasswordChangeResponse)
async def change_password(
    body: PasswordChangeRequest,
    request: Request,
    session_service: SessionTokenService = Depends(get_session_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> PasswordChangeResponse:
    """First sign-in with a temporary password: only a password-verified, not yet authenticated session gets here."""
    claims = _claims_from_cookie(request, session_service, require_mfa=False)
    minimum = await _password_min_length()
    try:
        outcome = await auth_service.change_password(claims, body.current_password, body.new_password,
                                                     min_length=minimum)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=get_message(_PASSWORD_PROBLEMS[str(exc)], min_length=minimum)
                            if str(exc) == "LENGTH" else get_message(_PASSWORD_PROBLEMS[str(exc)])) from None
    except (AuthenticationError, InvalidSessionError):
        raise HTTPException(status_code=401, detail=get_message("API_INVALID_CREDENTIALS")) from None
    return PasswordChangeResponse(requires=next_step(outcome))


@router_v1.post("/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
) -> LoginResponse:
    try:
        result = await auth_service.login(
            body.username, body.password,
            bank_id=body.bank_id,
            entity_type=body.entity_type,
        )
    except AccountLockedError:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=get_message("API_ACCOUNT_LOCKED_DUE_TO_REPEATED"),
        )
    except AuthenticationError:
        # Uniform message — never reveal whether the username exists
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=get_message("UI_LOGINPAGE_INVALID_USERNAME_OR_PASSWORD"),
        )

    _set_session_cookie(response, result.interim_session)
    if result.outcome == LoginOutcome.DEV_BYPASS:
        # Full session already issued — signal frontend to skip MFA step.
        return LoginResponse(
            outcome=result.outcome.value,
            requires="none",
            csrf_token=result.interim_session.csrf_token,
        )
    requires = next_step(result.outcome)
    return LoginResponse(
        outcome=result.outcome.value,
        requires=requires,
        csrf_token=result.interim_session.csrf_token,
    )


@router_v1.post("/mfa/verify", response_model=AuthOkResponse)
async def mfa_verify(
    body: CodeRequest,
    request: Request,
    response: Response,
    session_service: SessionTokenService = Depends(get_session_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthOkResponse:
    claims = _claims_from_cookie(request, session_service, require_mfa=False)
    try:
        full = await auth_service.verify_mfa(claims, body.code)
    except (AuthenticationError, MFANotEnrolledError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_CODE"))
    except InvalidSessionError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_SESSION_STATE"))
    _set_session_cookie(response, full)
    return AuthOkResponse(status="OK", csrf_token=full.csrf_token)


@router_v1.post("/mfa/enrol/begin", response_model=EnrollBeginResponse)
async def mfa_enrol_begin(
    request: Request,
    session_service: SessionTokenService = Depends(get_session_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> EnrollBeginResponse:
    claims = _claims_from_cookie(request, session_service, require_mfa=False)
    try:
        challenge = await auth_service.begin_enrollment(claims)
    except InvalidSessionError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_SESSION_STATE"))
    return EnrollBeginResponse(secret=challenge.secret, otpauth_uri=challenge.otpauth_uri)


@router_v1.post("/mfa/enrol/confirm", response_model=AuthOkResponse)
async def mfa_enrol_confirm(
    body: CodeRequest,
    request: Request,
    response: Response,
    session_service: SessionTokenService = Depends(get_session_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthOkResponse:
    claims = _claims_from_cookie(request, session_service, require_mfa=False)
    try:
        full = await auth_service.confirm_enrollment(claims, body.code)
    except (AuthenticationError, MFANotEnrolledError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_CODE"))
    except InvalidSessionError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_SESSION_STATE"))
    _set_session_cookie(response, full)
    return AuthOkResponse(status="OK", csrf_token=full.csrf_token)


@router_v1.post("/refresh", response_model=AuthOkResponse)
async def refresh(
    request: Request,
    response: Response,
    session_service: SessionTokenService = Depends(get_session_service),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthOkResponse:
    claims = _claims_from_cookie(request, session_service, require_mfa=True)
    # A signed-out session must not be renewable: this route reads the cookie itself, so it checks revocation itself.
    if await _is_revoked(request, claims.session_id):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_SESSION"))
    try:
        new = await auth_service.refresh(claims)
    except InvalidSessionError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message("API_INVALID_SESSION_STATE"))
    _set_session_cookie(response, new)
    return AuthOkResponse(status="OK", csrf_token=new.csrf_token)


@router_v1.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    redis=Depends(get_redis),
) -> LogoutResponse:
    # Write a revocation record so the JTI is rejected by AuthenticationMiddleware
    # even if the httpOnly cookie was captured (e.g., network intercept, XSS on a
    # misconfigured CSP). TTL = remaining session lifetime so Redis auto-expires it.
    token = request.cookies.get(_COOKIE)
    if token:
        session_service = getattr(request.app.state, "session_service", None)
        if session_service is not None:
            try:
                import datetime as _dt
                claims = session_service.validate(token)
                auth_service = getattr(request.app.state, "auth_service", None)
                if auth_service is not None:
                    await auth_service.record_logout(claims)
                remaining_ttl = max(1, int(claims.expires_at - time.time()))
                expires_dt = _dt.datetime.fromtimestamp(claims.expires_at, tz=_dt.timezone.utc)

                # Primary: Redis (fast lookup on every request)
                if redis is not None:
                    await redis.setex(
                        f"revoked:session:{claims.session_id}",
                        remaining_ttl,
                        "1",
                    )

                # Fallback: YugabyteDB (survives Redis restart)
                db = getattr(request.app.state, "db_pool_cts", None)
                if db is not None:
                    await db.execute(
                        """
                        INSERT INTO cts.revoked_sessions
                            (session_id, bank_id, user_id, revoked_at, expires_at)
                        VALUES ($1, $2, $3, now(), $4)
                        ON CONFLICT (session_id) DO NOTHING
                        """,
                        claims.session_id,
                        claims.bank_id,
                        claims.user_id,
                        expires_dt,
                    )

                log.info(
                    "auth.session_revoked",
                    bank_id=claims.bank_id,
                    user_id=claims.user_id,
                )
            except Exception:
                pass  # expired / invalid token — cookie clear is still the primary control

    _clear_session_cookie(response)
    return LogoutResponse(status="OK")


@router_v1.get("/session", response_model=SessionResponse)
async def whoami(
    request: Request,
    session_service: SessionTokenService = Depends(get_session_service),
) -> SessionResponse:
    claims = _claims_from_cookie(request, session_service, require_mfa=True)
    return SessionResponse(
        user_id=claims.user_id,
        username=claims.username,
        bank_id=claims.bank_id,
        bank_type=claims.bank_type,
        role=claims.role,
        permission_level=claims.permission_level,
        pu_ids=claims.pu_ids,
        mfa_authenticated=claims.mfa_authenticated,
    )
