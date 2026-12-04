"""Master-key providers. The master key never leaves the provider: it only wraps and unwraps data keys.

`astra_default` and `bank_vault` are both Vault transit engines (different address, mount, key and token).
"""
from __future__ import annotations

import base64
import re
from typing import Optional, Protocol
from urllib.parse import urlsplit

import httpx

from shared.messages import get_message

_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class KeyServiceUnavailable(Exception):
    """The key service did not answer usefully. Callers must never fall back to clear text."""


class KeyProvider(Protocol):
    async def wrap(self, dek: bytes) -> tuple[int, bytes]: ...
    async def unwrap(self, wrapped: bytes) -> bytes: ...
    async def latest_version(self) -> int: ...


class VaultTransitProvider:
    def __init__(self, address: str, token: str, key_name: str, *, mount: str = "transit",
                 timeout: float = 5.0, verify: object = True, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        parts = urlsplit(address)
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS):
            raise ValueError(get_message("PLATFORM_KEY_SERVICE_NEEDS_TLS"))
        for name in (key_name, mount):
            if not _NAME.match(name):
                raise ValueError(get_message("PLATFORM_KEY_NAME_INVALID"))
        if verify is False:
            raise ValueError(get_message("PLATFORM_KEY_SERVICE_NEEDS_TLS"))
        self._key, self._mount = key_name, mount
        self._client_args = dict(base_url=address, headers={"X-Vault-Token": token}, timeout=timeout,
                                 verify=verify, transport=transport)

    async def _call(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        try:
            async with httpx.AsyncClient(**self._client_args) as client:
                response = await client.request(method, f"/v1/{self._mount}/{path}/{self._key}", json=body)
            response.raise_for_status()
            return response.json()["data"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            # only the exception type: request details could carry the token or key material
            raise KeyServiceUnavailable(get_message("PLATFORM_KEY_SERVICE_UNAVAILABLE", error=type(exc).__name__)) from None

    async def wrap(self, dek: bytes) -> tuple[int, bytes]:
        data = await self._call("POST", "encrypt", {"plaintext": base64.b64encode(dek).decode()})
        wrapped = data["ciphertext"]                       # vault:v<n>:...
        return int(wrapped.split(":")[1].lstrip("v")), wrapped.encode()

    async def unwrap(self, wrapped: bytes) -> bytes:
        data = await self._call("POST", "decrypt", {"ciphertext": wrapped.decode()})
        return base64.b64decode(data["plaintext"])

    async def latest_version(self) -> int:
        return int((await self._call("GET", "keys"))["latest_version"])
