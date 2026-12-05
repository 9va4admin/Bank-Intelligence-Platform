"""Rules for registration addresses and passwords. No input or output."""
from __future__ import annotations

import re
import secrets
from typing import Optional

_ADDRESS = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>.]+$")


def email_allowed(email: str, domains: list) -> bool:
    """The part after @ must be exactly one of the bank's listed domains. No list: nothing is accepted."""
    address = email.strip().lower()
    if not _ADDRESS.match(address):
        return False
    allowed = {str(d).strip().lower().lstrip("@") for d in domains or []}
    return address.rsplit("@", 1)[1] in allowed


def password_problem(new: str, *, old: str, username: str, min_length: int) -> Optional[str]:
    """None when the password is acceptable, otherwise which rule it breaks."""
    if len(new) < min_length:
        return "LENGTH"
    if new == old:
        return "SAME_AS_OLD"
    name = username.split("@")[0].lower()
    if len(name) >= 4 and name in new.lower():
        return "CONTAINS_NAME"
    if len(set(new)) < 5:
        return "TOO_SIMPLE"
    return None


def temporary_password() -> str:
    return secrets.token_urlsafe(15)
