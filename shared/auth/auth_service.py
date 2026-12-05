"""AuthService — the local login -> MFA -> session state machine.

Business logic lives here (per api.md: routers stay thin). The router owns HTTP
cookies + CSRF; this owns the security-critical decisions.

Mandatory MFA, no backup codes:
  password OK, enrolled     -> MFA_REQUIRED           -> verify_mfa       -> full session
  password OK, not enrolled -> MFA_ENROLLMENT_REQUIRED -> begin+confirm    -> full session
A password alone NEVER produces a full session: the interim session is always
issued with mfa_authenticated=False. Only verify_mfa / confirm_enrollment mint a
session with mfa_authenticated=True.

bank_type/permission_level are derived fail-closed: bank_type follows entity_type
deterministically; an absent permission_level becomes READ_ONLY (least privilege),
never EDIT/ADMIN — this is the ASTRA-04 fail-closed rule applied at issuance.
"""
from __future__ import annotations

import datetime
from enum import Enum
from typing import Optional, Protocol

import structlog
from pydantic import BaseModel, ConfigDict

from argon2 import PasswordHasher

from shared.audit import request_origin
from shared.user_management import policy as password_policy
from shared.auth.connectors.base import ASTRAIdentity
from shared.auth.connectors.local import LocalCredentials
from shared.auth.exceptions import AuthenticationError, InvalidSessionError
from shared.auth.mfa import EnrollmentChallenge, TOTPMFAService
from shared.auth.session_token import IssuedSession, SessionClaims, SessionTokenService
from shared.messages import get_message

log = structlog.get_logger()


class LoginOutcome(str, Enum):
    MFA_REQUIRED = "MFA_REQUIRED"                        # enrolled — supply a TOTP code
    MFA_ENROLLMENT_REQUIRED = "MFA_ENROLLMENT_REQUIRED"  # first login — enrol then confirm
    DEV_BYPASS = "DEV_BYPASS"                            # dev-only: MFA skipped, full session issued
    PASSWORD_CHANGE_REQUIRED = "PASSWORD_CHANGE_REQUIRED"   # temporary password: change it before anything else


class LoginResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)
    outcome: LoginOutcome
    interim_session: IssuedSession   # mfa_authenticated=False normally; True only on DEV_BYPASS


class AccountEnrollmentStore(Protocol):
    """Reads/writes the totp_enrolled flag on platform.local_auth_accounts."""

    async def is_totp_enrolled(self, user_id: str) -> bool: ...
    async def set_totp_enrolled(self, user_id: str, enrolled: bool) -> None: ...


_hasher = PasswordHasher()


def _derive_bank_type(identity: ASTRAIdentity) -> str:
    if identity.bank_type in ("SB", "SMB"):
        return identity.bank_type
    # entity_type is a required Literal — deterministic, not a fail-open guess
    return "SMB" if identity.entity_type == "smb" else "SB"


def _derive_permission_level(identity: ASTRAIdentity) -> str:
    if identity.permission_level in ("ADMIN", "EDIT", "READ_ONLY"):
        return identity.permission_level
    return "READ_ONLY"  # fail closed — never default to a write-capable level


class AuthService:
    def __init__(
        self,
        mfa: TOTPMFAService,
        session_service: SessionTokenService,
        account_store: AccountEnrollmentStore,
        connector=None,            # single AuthConnector — backward-compat / tests
        connector_factory=None,    # AuthConnectorFactory — production path
        dev_mode: bool = False,    # when True, password alone → full session (never in prod)
        db_pool=None,              # asyncpg Pool — optional; absent → no DB writes (test mode)
    ) -> None:
        if connector is None and connector_factory is None:
            raise ValueError(get_message("PLATFORM_EITHER_CONNECTOR_OR_CONNECTOR_FACTOR"))
        self._connector = connector
        self._connector_factory = connector_factory
        self._mfa = mfa
        self._session = session_service
        self._accounts = account_store
        self._dev_mode = dev_mode
        self._db = db_pool

    # -- DB persistence helpers --------------------------------------------- #

    async def _persist_session(self, session: IssuedSession) -> None:
        """INSERT full session into platform.user_sessions. Fire-and-forget on error."""
        if self._db is None:
            return
        try:
            expires_at = datetime.datetime.fromtimestamp(session.expires_at, tz=datetime.timezone.utc)
            async with self._db.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO platform.user_sessions
                        (session_id, user_id, bank_id, expires_at, user_agent, ip_address)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    ON CONFLICT (session_id) DO NOTHING
                    """,
                    session.session_id,
                    session.claims.user_id,
                    session.claims.bank_id,
                    expires_at,
                    request_origin.origin()[1] or None,
                    request_origin.origin()[0] or None,
                )
        except Exception:
            log.warning("auth.session.persist_failed", session_id=session.session_id)
        from shared.alerting.directory import record_sign_in
        await record_sign_in(self._db, session.claims.bank_id, session.claims.user_id, session.claims.role)

    async def _log_event(
        self,
        *,
        bank_id: str,
        bank_type: str,
        user_id: str,
        event_type: str,
        session_id: Optional[str] = None,
        failure_reason: Optional[str] = None,
        username: Optional[str] = None,
        role: Optional[str] = None,
        mfa_used: bool = False,
    ) -> None:
        """INSERT a row into platform.login_events. Fire-and-forget on error."""
        if self._db is None:
            return
        ip_address, user_agent = request_origin.origin()
        try:
            async with self._db.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO platform.login_events
                        (bank_id, bank_type, user_id, event_type, ip_address,
                         user_agent, session_id, failure_reason, username, role, mfa_used)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                    """,
                    bank_id, bank_type, user_id, event_type,
                    ip_address or None, user_agent or None, session_id, failure_reason, username, role, mfa_used,
                )
        except Exception as exc:  # noqa: BLE001
            log.error("auth.login_event.persist_failed", event_type=event_type, user_id=user_id, error=type(exc).__name__)

    async def _end_session(self, session_id: str, reason: str) -> None:
        if self._db is None:
            return
        try:
            async with self._db.acquire() as conn:
                await conn.execute(
                    "UPDATE platform.user_sessions SET revoked_at = now(), revoke_reason = $2 "
                    "WHERE session_id = $1 AND revoked_at IS NULL", session_id, reason)
        except Exception as exc:  # noqa: BLE001
            log.error("auth.session.end_not_recorded", session_id=session_id, error=type(exc).__name__)

    async def record_logout(self, claims: SessionClaims) -> None:
        await self._end_session(claims.session_id, "LOGOUT")
        await self._log_event(bank_id=claims.bank_id, bank_type=claims.bank_type, user_id=claims.user_id,
                              username=claims.username, role=claims.role, event_type="LOGOUT",
                              session_id=claims.session_id)

    # -- stage 1: password -------------------------------------------------- #

    async def login(
        self,
        username: str,
        password: str,
        bank_id: str = "",
        entity_type: str = "sb",
        entity_id: Optional[str] = None,
    ) -> LoginResult:
        """Verify password, then issue a half-session and say what MFA step is next.

        Raises AuthenticationError / AccountLockedError from the connector on
        failure — the caller returns 401 with a uniform message.
        """
        if self._connector_factory is not None:
            connector = self._connector_factory.get_connector(
                entity_type, entity_id if entity_id is not None else bank_id
            )
        else:
            connector = self._connector

        try:
            identity: ASTRAIdentity = await connector.authenticate(
                LocalCredentials(username=username, password=password, bank_id=bank_id)
            )
        except AuthenticationError:
            await self._log_event(
                bank_id=bank_id, bank_type="SB", user_id=username,
                username=username, event_type="LOGIN_FAILED", failure_reason="INVALID_CREDENTIALS",
            )
            raise

        if await self._must_change(identity.user_id):
            return LoginResult(outcome=LoginOutcome.PASSWORD_CHANGE_REQUIRED,
                               interim_session=self._issue_from_identity(identity, mfa_authenticated=False))

        # Dev bypass: skip MFA entirely and issue a full session immediately.
        # Never active in production — dev_mode is wired from ASTRA_ENV at startup.
        if self._dev_mode:
            full = self._issue_from_identity(identity, mfa_authenticated=True)
            await self._persist_session(full)
            await self._log_event(
                bank_id=identity.bank_id, bank_type=_derive_bank_type(identity),
                user_id=identity.user_id, event_type="LOGIN_SUCCESS",
                username=identity.username, role=identity.role,
                session_id=full.session_id,
            )
            log.warning(
                "auth.login.dev_bypass",
                user_id=identity.user_id, bank_id=identity.bank_id,
                msg="MFA skipped — ASTRA_ENV=development",
            )
            return LoginResult(outcome=LoginOutcome.DEV_BYPASS, interim_session=full)

        enrolled = await self._accounts.is_totp_enrolled(identity.user_id)
        interim = self._issue_from_identity(identity, mfa_authenticated=False)
        outcome = (
            LoginOutcome.MFA_REQUIRED if enrolled else LoginOutcome.MFA_ENROLLMENT_REQUIRED
        )
        log.info(
            "auth.login.password_ok",
            user_id=identity.user_id, bank_id=identity.bank_id, outcome=outcome.value,
        )
        return LoginResult(outcome=outcome, interim_session=interim)

    # -- temporary password: must be replaced before MFA --------------------- #

    async def _must_change(self, user_id: str) -> bool:
        check = getattr(self._accounts, "must_change_password", None)     # identity-provider stores have none
        return bool(await check(user_id)) if check is not None else False

    async def _require_own_password(self, user_id: str) -> None:
        if await self._must_change(user_id):
            raise AuthenticationError(get_message("API_PASSWORD_CHANGE_REQUIRED"))

    async def change_password(self, interim: SessionClaims, current: str, new: str, *, min_length: int) -> LoginOutcome:
        """Replaces the temporary password, then says which MFA step comes next. ValueError: the new one is refused."""
        self._require_half_session(interim)
        try:
            _hasher.verify(await self._accounts.password_hash(interim.user_id), current)
        except Exception:
            await self._log_event(bank_id=interim.bank_id, bank_type=interim.bank_type, user_id=interim.user_id,
                                  username=interim.username, role=interim.role, event_type="LOGIN_FAILED",
                                  failure_reason="WRONG_CURRENT_PASSWORD")
            raise AuthenticationError(get_message("API_INVALID_CREDENTIALS")) from None
        problem = password_policy.password_problem(new, old=current, username=interim.username, min_length=min_length)
        if problem is not None:
            raise ValueError(problem)
        await self._accounts.set_password(interim.user_id, _hasher.hash(new))
        await self._log_event(bank_id=interim.bank_id, bank_type=interim.bank_type, user_id=interim.user_id,
                              username=interim.username, role=interim.role, event_type="PASSWORD_CHANGED")
        enrolled = await self._accounts.is_totp_enrolled(interim.user_id)
        return LoginOutcome.MFA_REQUIRED if enrolled else LoginOutcome.MFA_ENROLLMENT_REQUIRED

    # -- stage 2a: verify (already enrolled) -------------------------------- #

    async def verify_mfa(self, interim: SessionClaims, code: str) -> IssuedSession:
        self._require_half_session(interim)
        await self._require_own_password(interim.user_id)
        ok = await self._mfa.verify(interim.user_id, code)
        if not ok:
            log.warning("auth.mfa.verify_failed", user_id=interim.user_id)
            await self._log_event(
                bank_id=interim.bank_id, bank_type=interim.bank_type,
                user_id=interim.user_id, event_type="TOTP_FAILED",
                username=interim.username, role=interim.role, mfa_used=True,
                failure_reason="TOTP_MISMATCH",
            )
            raise AuthenticationError(get_message("PLATFORM_INVALID_MFA_CODE"))
        log.info("auth.mfa.verified", user_id=interim.user_id)
        session = self._issue_from_claims(interim, mfa_authenticated=True)
        await self._persist_session(session)
        await self._log_event(
            bank_id=interim.bank_id, bank_type=interim.bank_type,
            user_id=interim.user_id, event_type="LOGIN_SUCCESS",
            username=interim.username, role=interim.role, mfa_used=True,
            session_id=session.session_id,
        )
        return session

    # -- stage 2b: enrol then confirm (first login) ------------------------- #

    async def begin_enrollment(self, interim: SessionClaims) -> EnrollmentChallenge:
        self._require_half_session(interim)
        await self._require_own_password(interim.user_id)
        return await self._mfa.begin_enrollment(interim.user_id, interim.username)

    async def confirm_enrollment(self, interim: SessionClaims, code: str) -> IssuedSession:
        self._require_half_session(interim)
        await self._require_own_password(interim.user_id)
        ok = await self._mfa.confirm_enrollment(interim.user_id, code)
        if not ok:
            log.warning("auth.mfa.enroll_failed", user_id=interim.user_id)
            await self._log_event(
                bank_id=interim.bank_id, bank_type=interim.bank_type,
                user_id=interim.user_id, event_type="TOTP_FAILED",
                username=interim.username, role=interim.role, mfa_used=True,
                failure_reason="TOTP_MISMATCH",
            )
            raise AuthenticationError(get_message("PLATFORM_INVALID_ENROLMENT_CODE"))
        await self._accounts.set_totp_enrolled(interim.user_id, True)
        log.info("auth.mfa.enrolled", user_id=interim.user_id)
        session = self._issue_from_claims(interim, mfa_authenticated=True)
        await self._persist_session(session)
        await self._log_event(
            bank_id=interim.bank_id, bank_type=interim.bank_type,
            user_id=interim.user_id, event_type="LOGIN_SUCCESS",
            username=interim.username, role=interim.role, mfa_used=True,
            session_id=session.session_id,
        )
        return session

    # -- refresh (full session -> full session, sliding expiry) ------------- #

    async def refresh(self, claims: SessionClaims) -> IssuedSession:
        if not claims.mfa_authenticated:
            raise InvalidSessionError(get_message("PLATFORM_CANNOT_REFRESH_A_PRE_MFA"))
        renewed = self._issue_from_claims(claims, mfa_authenticated=True)
        # a renewal has a new session id: record it, so it can be seen and ended
        await self._persist_session(renewed)
        await self._end_session(claims.session_id, "RENEWED")
        return renewed

    # -- internals ---------------------------------------------------------- #

    @staticmethod
    def _require_half_session(claims: SessionClaims) -> None:
        if claims.mfa_authenticated:
            raise InvalidSessionError(get_message("PLATFORM_SESSION_IS_ALREADY_MFA_AUTHENTICATED"))

    def _issue_from_identity(self, identity: ASTRAIdentity, *, mfa_authenticated: bool) -> IssuedSession:
        return self._session.issue(
            user_id=identity.user_id,
            username=identity.username,
            bank_id=identity.bank_id,
            bank_type=_derive_bank_type(identity),
            permission_level=_derive_permission_level(identity),
            role=identity.role,
            entity_type=identity.entity_type,
            entity_id=identity.entity_id,
            pu_ids=identity.pu_ids,
            branch_ids=identity.branch_ids,
            mfa_authenticated=mfa_authenticated,
        )

    def _issue_from_claims(self, c: SessionClaims, *, mfa_authenticated: bool) -> IssuedSession:
        return self._session.issue(
            user_id=c.user_id,
            username=c.username,
            bank_id=c.bank_id,
            bank_type=c.bank_type,
            permission_level=c.permission_level,
            role=c.role,
            entity_type=c.entity_type,
            entity_id=c.entity_id,
            pu_ids=c.pu_ids,
            branch_ids=c.branch_ids,
            mfa_authenticated=mfa_authenticated,
            # Only a renewal of a full session keeps the CSRF token; completing MFA still gets a new one.
            csrf_token=c.csrf_token if c.mfa_authenticated else None,
        )
