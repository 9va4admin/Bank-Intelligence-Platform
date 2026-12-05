"""Sends the first (temporary) password. The password is never logged."""
from __future__ import annotations

import uuid
from typing import Any, Awaitable, Callable, Optional

from shared.messages import get_message
from shared.notifications.factory import read_smtp_settings


async def build_sender(config_service: Any, bank_id: str) -> Optional[Callable[[str, str, int], Awaitable[None]]]:
    """None when email is not set up: then no account can be created, because nobody could receive its password."""
    settings = await read_smtp_settings(config_service)
    if settings is None:
        return None

    async def send(email: str, password: str, valid_hours: int) -> None:
        from shared.notifications.email_channel import EmailChannel

        try:
            address = config_service.get_platform("web.base_url")
        except Exception:  # noqa: BLE001 - the mail still works without a link
            address = ""
        channel = EmailChannel(settings.host, settings.port, settings.from_address, bank_id,
                               username=settings.username, password=settings.password, security=settings.security,
                               ca_file=settings.ca_file)
        channel.connect()
        await channel.send_text(
            email, get_message("PLATFORM_EMAIL_FIRST_PASSWORD_SUBJECT"),
            get_message("PLATFORM_EMAIL_FIRST_PASSWORD_BODY", email=email, password=password,
                        valid_hours=valid_hours, address=address),
            reference=str(uuid.uuid4()))

    return send
