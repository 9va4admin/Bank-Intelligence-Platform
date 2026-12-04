"""Envelope encryption (AES-256-GCM).

Stored value:  b"AE" | format(1) | len key_id(1) | key_id | key version(4) | len wrapped(2) | wrapped data key
               | nonce(12) | ciphertext+tag
Everything before the nonce, and the place the value belongs to, is authenticated: a value that is altered
or copied to another bank, table, column or record does not decrypt.
"""
from __future__ import annotations

import hmac
import os
import struct
import time
from typing import Callable, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict

from shared.crypto.providers import KeyProvider
from shared.messages import get_message

_MAGIC = b"AE\x01"
_NONCE = 12
_DECRYPT_CACHE_MAX = 1000


class DecryptionError(Exception):
    """The value cannot be decrypted. Never replaced by the stored bytes."""


class FieldContext(BaseModel):
    model_config = ConfigDict(frozen=True)
    bank_id: str
    table: str
    column: str
    record_id: str

    def aad(self) -> bytes:
        parts = (self.bank_id, self.table, self.column, self.record_id)
        return b"".join(struct.pack(">I", len(p.encode())) + p.encode() for p in parts)


def _parse(blob: bytes) -> tuple[str, int, bytes, bytes, bytes]:
    """Returns key id, key version, wrapped data key, header, nonce+ciphertext."""
    try:
        if blob[:3] != _MAGIC:
            raise ValueError
        at = 4 + blob[3]
        key_id = blob[4:at].decode()
        version, wrapped_len = struct.unpack(">IH", blob[at:at + 6])
        end = at + 6 + wrapped_len
        if len(blob) < end + _NONCE + 16:
            raise ValueError
        return key_id, version, blob[at + 6:end], blob[:end], blob[end:]
    except (ValueError, TypeError, IndexError, struct.error):
        raise DecryptionError(get_message("PLATFORM_VALUE_NOT_ENCRYPTED_FORMAT")) from None


def key_id_of(blob: bytes) -> tuple[str, int]:
    key_id, version, *_ = _parse(blob)
    return key_id, version


class EnvelopeCipher:
    """One per bank. `providers` maps key id ("provider/key name") to its provider; writes use the active one,
    reads use whichever the value names. Data keys are cached for a bounded time (and, for writes, a bounded
    number of uses), so a short key-service outage does not stop processing."""

    def __init__(self, providers: Mapping[str, KeyProvider], active_key_id: str, *, cache_ttl_seconds: float = 300,
                 max_uses: int = 1000, clock: Callable[[], float] = time.monotonic) -> None:
        if active_key_id not in providers:
            raise ValueError(get_message("PLATFORM_ACTIVE_KEY_NOT_CONFIGURED", key_id=active_key_id))
        self._providers = dict(providers)
        self.active_key_id = active_key_id
        self._ttl, self._max_uses, self._clock = cache_ttl_seconds, max_uses, clock
        self._write: tuple[bytes, bytes, float, int] | None = None      # data key, header, created, uses
        self._read: dict[tuple[str, bytes], tuple[bytes, float]] = {}

    @property
    def key_ids(self) -> list[str]:
        return list(self._providers)

    async def _write_key(self) -> tuple[bytes, bytes]:
        now = self._clock()
        if self._write is not None:
            dek, header, created, uses = self._write
            if now - created < self._ttl and uses < self._max_uses:
                self._write = (dek, header, created, uses + 1)
                return dek, header
        dek = AESGCM.generate_key(bit_length=256)
        version, wrapped = await self._providers[self.active_key_id].wrap(dek)
        key_id = self.active_key_id.encode()
        header = _MAGIC + bytes([len(key_id)]) + key_id + struct.pack(">IH", version, len(wrapped)) + wrapped
        self._write = (dek, header, now, 1)
        return dek, header

    async def encrypt(self, plaintext: bytes, context: FieldContext) -> bytes:
        dek, header = await self._write_key()
        nonce = os.urandom(_NONCE)
        return header + nonce + AESGCM(dek).encrypt(nonce, plaintext, header + context.aad())

    async def decrypt(self, blob: bytes, context: FieldContext) -> bytes:
        key_id, _version, wrapped, header, body = _parse(blob)
        provider = self._providers.get(key_id)
        if provider is None:
            raise DecryptionError(get_message("PLATFORM_ACTIVE_KEY_NOT_CONFIGURED", key_id=key_id))
        now = self._clock()
        cached = self._read.get((key_id, wrapped))
        if cached is not None and now - cached[1] < self._ttl:
            dek = cached[0]
        else:
            dek = await provider.unwrap(wrapped)
            if len(self._read) >= _DECRYPT_CACHE_MAX:
                self._read.clear()
            self._read[(key_id, wrapped)] = (dek, now)
        try:
            return AESGCM(dek).decrypt(body[:_NONCE], body[_NONCE:], header + context.aad())
        except (InvalidTag, ValueError):
            raise DecryptionError(get_message("PLATFORM_VALUE_FAILED_VERIFICATION")) from None

    async def needs_reencrypt(self, blob: bytes) -> bool:
        key_id, version = key_id_of(blob)
        return key_id != self.active_key_id or version < await self._providers[key_id].latest_version()

    async def reencrypt(self, blob: bytes, context: FieldContext) -> bytes:
        plaintext = await self.decrypt(blob, context)
        self._write = None                                   # pick up a rotated or newly chosen key
        return await self.encrypt(plaintext, context)

    async def check_key(self, key_id: str) -> None:
        """Wrap, unwrap and compare. Run before a key is made active."""
        provider = self._providers[key_id]
        probe = os.urandom(32)
        _version, wrapped = await provider.wrap(probe)
        if not hmac.compare_digest(await provider.unwrap(wrapped), probe):
            raise DecryptionError(get_message("PLATFORM_VALUE_FAILED_VERIFICATION"))
