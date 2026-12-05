"""The rules for accounts and passwords."""
import pytest

from shared.user_management import policy


@pytest.mark.parametrize("email,domains,ok", [
    ("asha@bank.co.in", ["bank.co.in"], True),
    ("Asha@BANK.co.in", ["@bank.co.in"], True),
    ("asha@evil-bank.co.in", ["bank.co.in"], False),
    ("asha@bank.co.in.evil.com", ["bank.co.in"], False),
    ("asha@mail.bank.co.in", ["bank.co.in"], False),      # a subdomain must be listed itself
    ("a@b@bank.co.in", ["bank.co.in"], False),
    ("asha", ["bank.co.in"], False),
    ("asha@bank.co.in", [], False),                        # nothing configured: nobody can be registered
])
def test_only_addresses_in_an_allowed_domain_are_accepted(email, domains, ok):
    assert policy.email_allowed(email, domains) is ok


@pytest.mark.parametrize("new,problem", [
    ("short1!A", "LENGTH"),
    ("asha.rao-2026-pass", "CONTAINS_NAME"),
    ("aaaaaaaaaaaaaaaa", "TOO_SIMPLE"),
    ("Temp-password-123", "SAME_AS_OLD"),
    ("correct horse battery 9", None),
])
def test_a_new_password_is_checked(new, problem):
    assert policy.password_problem(new, old="Temp-password-123", username="asha.rao@bank.co.in", min_length=12) == problem


def test_temporary_passwords_are_long_and_never_repeat():
    made = {policy.temporary_password() for _ in range(50)}
    assert len(made) == 50 and all(len(p) >= 16 for p in made)
