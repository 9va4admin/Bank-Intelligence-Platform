"""
Canceled Leaf Bloom Filter — Gemini Fix B.

Probabilistic Redis filter for canceled cheque serial numbers.
Checked BEFORE any vLLM call — saves ~500ms GPU time for invalid instruments.

Uses RedisBloom (BF.ADD / BF.EXISTS / BF.RESERVE) if available.
On a plain Redis (the command is unknown) it keeps its own bit array with SETBIT/GETBIT, so no extra image is needed.
The array's size and hash count are stored beside it by the first writer, so processes with different settings agree.

Redis key: bloom:canceled:{bank_id}
Updated every 15 minutes by DeltaVaultSyncWorkflow.

False positives (rate < 0.1%): acceptable — route to human review, not auto-confirm.
False negatives: structurally impossible with Bloom filters (no false negatives).
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

import structlog

log = structlog.get_logger()


def leaf_item(account_number: str, cheque_number: str) -> str:
    """What the filter remembers: one cheque of one account (cheque numbers repeat across accounts). Hashed, so the
    account number never reaches Redis."""
    leaf = f"{account_number.strip()}|{cheque_number.strip().zfill(6)}"
    return hashlib.sha256(leaf.encode()).hexdigest()


def _no_addon(exc: Exception) -> bool:
    return "unknown command" in str(exc).lower()


def _positions(serial: str, size: int, hashes: int) -> list[int]:
    digest = hashlib.sha256(serial.encode()).digest()
    first, step = int.from_bytes(digest[:8], "big"), int.from_bytes(digest[8:16], "big") | 1
    return [(first + n * step) % size for n in range(hashes)]


class CanceledLeafBloom:
    """
    Bloom filter wrapper over Redis for canceled cheque serial numbers.

    Two modes (auto-detected):
      - RedisBloom (BF.*): native probabilistic data structure, best performance
      - Bitarray fallback: pure Redis SETBIT/GETBIT simulation if RedisBloom is absent
    """

    def __init__(
        self,
        redis_client: Any,
        bank_id: str,
        expected_items: int = 100_000,
        false_positive_rate: float = 0.001,
    ) -> None:
        self._redis = redis_client
        self._bank_id = bank_id
        self._expected_items = expected_items
        self._fpr = false_positive_rate
        self.redis_key = f"bloom:canceled:{bank_id}"
        self._bits_key = f"{self.redis_key}:bits"
        self._params_key = f"{self.redis_key}:bits:params"

    @property
    def expected_items(self) -> int:
        return self._expected_items

    @property
    def false_positive_rate(self) -> float:
        return self._fpr

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def initialize(self) -> None:
        """Create the Bloom filter in Redis. Safe to call multiple times (idempotent)."""
        try:
            await self._redis.execute_command(
                "BF.RESERVE",
                self.redis_key,
                self._fpr,
                self._expected_items,
            )
            log.info(
                "bloom.initialized",
                key=self.redis_key,
                capacity=self._expected_items,
                fpr=self._fpr,
            )
        except Exception as exc:
            if _no_addon(exc):
                log.info("bloom.using_builtin", key=self.redis_key)
                return
            # ERR item exists = already initialized — not an error
            if "exists" in str(exc).lower() or "item exists" in str(exc).lower():
                log.debug("bloom.already_exists", key=self.redis_key)
            else:
                log.warning("bloom.init_error", key=self.redis_key, error=str(exc))

    async def clear(self) -> None:
        """Delete the Bloom filter from Redis (full sync will rebuild it)."""
        await self._redis.delete(self.redis_key)
        await self._redis.delete(self._bits_key)
        await self._redis.delete(self._params_key)
        log.info("bloom.cleared", key=self.redis_key)

    # ── Write path ────────────────────────────────────────────────────────

    async def add_serial(self, serial: str) -> None:
        """Add a single canceled cheque serial number to the filter."""
        try:
            await self._redis.execute_command("BF.ADD", self.redis_key, serial)
        except Exception as exc:
            if _no_addon(exc):
                await self._add_builtin([serial])
                return
            log.warning("bloom.add_error", key=self.redis_key, error=str(exc))

    async def add_bulk(self, serials: list[str]) -> None:
        """Add multiple serials efficiently using BF.MADD."""
        if not serials:
            return
        try:
            await self._redis.execute_command("BF.MADD", self.redis_key, *serials)
            log.info("bloom.bulk_added", key=self.redis_key, count=len(serials))
        except Exception as exc:
            if _no_addon(exc):
                await self._add_builtin(serials)
                return
            log.warning(
                "bloom.bulk_add_error",
                key=self.redis_key,
                count=len(serials),
                error=str(exc),
            )
            # Fallback: individual adds
            for serial in serials:
                await self.add_serial(serial)

    # ── Built-in filter (plain Redis) ────────────────────────────────────

    async def _params(self) -> tuple[int, int] | None:
        raw = await self._redis.get(self._params_key)
        if raw is None:
            return None
        size, hashes = (raw.decode() if isinstance(raw, bytes) else raw).split(",")
        return int(size), int(hashes)

    async def _add_builtin(self, serials: list[str]) -> None:
        try:
            size = math.ceil(-self._expected_items * math.log(self._fpr) / math.log(2) ** 2)
            hashes = max(1, round(size / self._expected_items * math.log(2)))
            await self._redis.set(self._params_key, f"{size},{hashes}", nx=True)
            size, hashes = await self._params()
            for start in range(0, len(serials), 500):
                pipe = self._redis.pipeline(transaction=False)
                for serial in serials[start:start + 500]:
                    for pos in _positions(serial, size, hashes):
                        pipe.setbit(self._bits_key, pos, 1)
                await pipe.execute()
        except Exception as exc:
            log.warning("bloom.add_error", key=self._bits_key, count=len(serials), error=str(exc))

    async def _check_builtin(self, serial: str) -> bool:
        try:
            params = await self._params()
            if params is None:
                return False   # nothing was ever added
            pipe = self._redis.pipeline(transaction=False)
            for pos in _positions(serial, *params):
                pipe.getbit(self._bits_key, pos)
            return all(await pipe.execute())
        except Exception as exc:
            log.warning("bloom.check_error", key=self._bits_key, serial=serial[-4:], error=str(exc))
            return False   # same safe default as the add-on path: the core banking check still runs

    # ── Read path ────────────────────────────────────────────────────────

    async def check_serial(self, serial: str) -> bool:
        """
        Check if a cheque serial is likely canceled.

        Returns:
            True  → serial MAY be canceled (definite: needs human review)
            False → serial is definitely NOT canceled (safe to proceed to GPU)

        On Redis error: returns False (safe default — never block processing on Redis failure).
        """
        try:
            result = await self._redis.execute_command("BF.EXISTS", self.redis_key, serial)
            return bool(result)
        except Exception as exc:
            if _no_addon(exc):
                return await self._check_builtin(serial)
            log.warning(
                "bloom.check_error",
                key=self.redis_key,
                serial=serial[-4:],  # last 4 digits only — PII masking
                error=str(exc),
            )
            return False   # safe default: don't block on Redis failure

    # ── Observability ────────────────────────────────────────────────────

    async def stats(self) -> dict:
        """Return Bloom filter statistics from Redis (for Prometheus / Grafana)."""
        try:
            raw = await self._redis.execute_command("BF.INFO", self.redis_key)
            # BF.INFO returns flat list: [key, value, key, value, ...]
            result = {}
            if raw:
                pairs = list(raw)
                for i in range(0, len(pairs) - 1, 2):
                    key = pairs[i].decode() if isinstance(pairs[i], bytes) else str(pairs[i])
                    val = pairs[i + 1].decode() if isinstance(pairs[i + 1], bytes) else str(pairs[i + 1])
                    result[key] = val
            return result
        except Exception as exc:
            log.warning("bloom.stats_error", key=self.redis_key, error=str(exc))
            return {}
