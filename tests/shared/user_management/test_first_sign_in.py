"""A temporary password gets you only to the change-password step."""
import asyncio

import pytest
from argon2 import PasswordHasher

from shared.auth.auth_service import LoginOutcome
from shared.auth.exceptions import AuthenticationError
from tests.shared.auth.test_auth_service import _FakeAccounts, _service


class _Accounts(_FakeAccounts):
    def __init__(self, must_change=True):
        super().__init__(enrolled=["usr-001"])
        self.must_change = must_change
        self.hash = PasswordHasher().hash("Temp-password-123")

    async def must_change_password(self, user_id):
        return self.must_change

    async def password_hash(self, user_id):
        return self.hash

    async def set_password(self, user_id, password_hash):
        self.hash, self.must_change = password_hash, False


def _with(accounts):
    svc, _, _, sessions = _service(enrolled=["usr-001"])
    svc._accounts = accounts
    return svc, sessions


def test_signing_in_with_a_temporary_password_asks_for_a_new_one_and_nothing_else_is_possible():
    svc, sessions = _with(_Accounts())
    result = asyncio.run(svc.login("ops1", "pw"))
    assert result.outcome == LoginOutcome.PASSWORD_CHANGE_REQUIRED
    half = sessions.validate(result.interim_session.token)
    assert half.mfa_authenticated is False
    for step in (svc.verify_mfa(half, "000000"), svc.begin_enrollment(half), svc.confirm_enrollment(half, "000000")):
        with pytest.raises(AuthenticationError):
            asyncio.run(step)


def test_changing_it_needs_the_current_password_and_a_good_new_one_then_sign_in_continues():
    accounts = _Accounts()
    svc, sessions = _with(accounts)
    half = sessions.validate(asyncio.run(svc.login("ops1", "pw")).interim_session.token)
    for current, new in (("wrong", "correct horse battery 9"), ("Temp-password-123", "short")):
        with pytest.raises((AuthenticationError, ValueError)):
            asyncio.run(svc.change_password(half, current, new, min_length=12))
    assert accounts.must_change
    outcome = asyncio.run(svc.change_password(half, "Temp-password-123", "correct horse battery 9", min_length=12))
    assert outcome == LoginOutcome.MFA_REQUIRED and not accounts.must_change
    assert PasswordHasher().verify(accounts.hash, "correct horse battery 9")


def test_an_ordinary_account_signs_in_as_before():
    svc, _ = _with(_Accounts(must_change=False))
    assert asyncio.run(svc.login("ops1", "pw")).outcome == LoginOutcome.MFA_REQUIRED
