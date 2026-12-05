"""User management on the real database (rolled back), with a stand-in mail sender."""
import time

import pytest
from argon2 import PasswordHasher
from fastapi import HTTPException

from shared.auth.connectors.local import LocalCredentials, YugabyteDBLocalAuthConnector
from shared.auth.exceptions import AuthenticationError
from shared.user_management import service
from tests.integration.test_sign_in_records_live import _Pool, conn, pytestmark  # noqa: F401


class _Mail:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    async def __call__(self, email, password, hours):
        if self.fail:
            raise RuntimeError("mail server down")
        self.sent.append((email, password, hours))


def _new(**changes):
    return dict(dict(bank_id="zzum", email="Asha.Rao@bank.co.in", display_name="Asha Rao", role="ops_manager",
                     bank_type="SB", permission_level="READ_ONLY", pu_id="ALL", branch_ids=[]), **changes)


async def _create(conn, mail, **changes):  # noqa: F811
    return await service.create_account(_Pool(conn), _new(**changes), domains=["bank.co.in"], valid_hours=24,
                                        send=mail, created_by="admin")


@pytest.mark.asyncio
async def test_a_new_user_gets_a_temporary_password_by_email_and_can_sign_in_with_it(conn):  # noqa: F811
    mail = _Mail()
    user_id, sent = await _create(conn, mail)
    assert sent and mail.sent[0][0] == "asha.rao@bank.co.in"
    row = await conn.fetchrow("SELECT * FROM platform.local_auth_accounts WHERE user_id = $1", user_id)
    assert row["must_change_password"] and row["password_expires_at"]
    assert (row["permission_level"], row["bank_type"], row["username"]) == ("READ_ONLY", "SB", "asha.rao@bank.co.in")
    assert mail.sent[0][1] not in str(dict(row))                      # only the hash is kept
    connector = YugabyteDBLocalAuthConnector("zzum", _Pool(conn))
    creds = LocalCredentials(username="asha.rao@bank.co.in", password=mail.sent[0][1])
    assert (await connector.authenticate(creds)).user_id == user_id
    await conn.execute("UPDATE platform.local_auth_accounts SET password_expires_at = now() - interval '1 minute' "
                       "WHERE user_id = $1", user_id)
    with pytest.raises(AuthenticationError):                          # an unused temporary password expires
        await connector.authenticate(creds)


@pytest.mark.asyncio
async def test_an_address_outside_the_allowed_domains_or_a_duplicate_is_refused(conn):  # noqa: F811
    mail = _Mail()
    for email in ("x@gmail.com",):
        with pytest.raises(HTTPException) as err:
            await _create(conn, mail, email=email)
        assert err.value.status_code == 422
    await _create(conn, mail)
    with pytest.raises(HTTPException) as err:
        await _create(conn, mail, email="asha.rao@BANK.co.in")
    assert err.value.status_code == 409 and len(mail.sent) == 1


@pytest.mark.asyncio
async def test_a_mail_failure_is_reported_and_a_reset_sends_a_new_password(conn):  # noqa: F811
    user_id, sent = await _create(conn, _Mail(fail=True))
    assert sent is False
    mail = _Mail()
    await conn.execute("INSERT INTO platform.user_sessions (session_id,user_id,bank_id,expires_at) "
                       "VALUES ('zzum-s',$1,'zzum', now() + interval '1 hour')", user_id)
    await conn.execute("UPDATE platform.local_auth_accounts SET failed_attempts = 5, locked_until = $2 "
                       "WHERE user_id = $1", user_id, time.time() + 600)
    assert await service.reset_password(_Pool(conn), None, bank_id="zzum", user_id=user_id, domains=["bank.co.in"],
                                        valid_hours=24, send=mail, reset_by="admin")
    row = await conn.fetchrow("SELECT * FROM platform.local_auth_accounts WHERE user_id = $1", user_id)
    assert (row["failed_attempts"], row["locked_until"], row["must_change_password"]) == (0, None, True)
    assert PasswordHasher().verify(row["password_hash"], mail.sent[0][1])
    assert await conn.fetchval("SELECT 1 FROM cts.revoked_sessions WHERE session_id = 'zzum-s'") == 1


@pytest.mark.asyncio
async def test_deactivating_ends_sessions_activating_unlocks_and_history_shows_both(conn):  # noqa: F811
    user_id, _ = await _create(conn, _Mail())
    await conn.execute("INSERT INTO platform.user_sessions (session_id,user_id,bank_id,expires_at) "
                       "VALUES ('zzum-d',$1,'zzum', now() + interval '1 hour')", user_id)
    pool = _Pool(conn)
    await service.set_active(pool, None, bank_id="zzum", user_id=user_id, active=False, changed_by="admin")
    assert await conn.fetchval("SELECT 1 FROM cts.revoked_sessions WHERE session_id = 'zzum-d'") == 1
    await service.set_active(pool, None, bank_id="zzum", user_id=user_id, active=True, changed_by="admin")
    assert await conn.fetchval("SELECT is_active FROM platform.local_auth_accounts WHERE user_id = $1", user_id)
    changes = [h["what"] for h in await service.history(pool, bank_id="zzum", user_id=user_id)]
    assert {"DEACTIVATED", "ACTIVATED", "FORCE_LOGOUT"} <= set(changes)
    with pytest.raises(HTTPException):
        await service.set_active(pool, None, bank_id="zzum", user_id="admin", active=False, changed_by="admin")
