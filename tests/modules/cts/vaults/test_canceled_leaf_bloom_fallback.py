"""The quick filter on a Redis without the filter add-on: it keeps its own bit array in plain Redis."""
import socket
import uuid

import pytest

from modules.cts.vaults.canceled_leaf_bloom import CanceledLeafBloom


class PlainRedis:
    """In-memory stand-in for a Redis that has no BF.* commands."""

    def __init__(self, as_bytes: bool = False):
        self.data: dict = {}
        self.as_bytes = as_bytes
        self.down = False

    async def execute_command(self, name, *args):
        raise Exception(f"ERR unknown command '{name}', with args beginning with: ")

    async def get(self, key):
        if self.down:
            raise ConnectionError("down")
        value = self.data.get(key)
        return value.encode() if self.as_bytes and value is not None else value

    async def set(self, key, value, nx=False):
        if not (nx and key in self.data):
            self.data[key] = value

    async def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)

    def pipeline(self, transaction=True):
        redis, calls = self, []

        class Pipe:
            def setbit(self, key, pos, bit):
                calls.append(lambda: redis.data.setdefault(key, set()).add(pos))

            def getbit(self, key, pos):
                calls.append(lambda: int(pos in redis.data.get(key, set())))

            async def execute(self):
                if redis.down:
                    raise ConnectionError("down")
                return [call() for call in calls]

        return Pipe()


def _bloom(redis, bank="b1", items=1000, rate=0.001):
    return CanceledLeafBloom(redis_client=redis, bank_id=bank, expected_items=items, false_positive_rate=rate)


@pytest.mark.asyncio
@pytest.mark.parametrize("as_bytes", [False, True])
async def test_an_added_serial_is_found_and_others_are_not(as_bytes):
    redis = PlainRedis(as_bytes)
    bloom = _bloom(redis)
    await bloom.initialize()
    await bloom.add_serial("000123")
    assert await bloom.check_serial("000123") is True
    assert await bloom.check_serial("000124") is False


@pytest.mark.asyncio
async def test_bulk_add_has_no_misses_and_few_false_matches():
    bloom = _bloom(PlainRedis(), items=1000, rate=0.001)
    added = [f"{n:06d}" for n in range(1000)]
    await bloom.add_bulk(added)
    assert all([await bloom.check_serial(s) for s in added])
    false = sum([await bloom.check_serial(f"{n:06d}") for n in range(500_000, 505_000)])
    assert false < 25   # 0.1% of 5000 is 5


@pytest.mark.asyncio
async def test_writer_and_reader_with_different_settings_still_agree():
    """The API and the worker build their own filter objects; a settings difference must not hide a stop."""
    redis = PlainRedis()
    await _bloom(redis, items=100_000, rate=0.001).add_serial("000007")
    assert await _bloom(redis, items=50, rate=0.1).check_serial("000007") is True


@pytest.mark.asyncio
async def test_banks_do_not_share_a_filter_and_clear_empties_it():
    redis = PlainRedis()
    await _bloom(redis, bank="a").add_serial("000001")
    assert await _bloom(redis, bank="b").check_serial("000001") is False
    await _bloom(redis, bank="a").clear()
    assert await _bloom(redis, bank="a").check_serial("000001") is False


@pytest.mark.asyncio
async def test_redis_failure_never_blocks_processing():
    redis = PlainRedis()
    bloom = _bloom(redis)
    await bloom.add_serial("000001")
    redis.down = True
    await bloom.add_serial("000002")   # logged, not raised
    assert await bloom.check_serial("000001") is False


def _redis_up() -> bool:
    try:
        socket.create_connection(("localhost", 16379), timeout=1).close()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not _redis_up(), reason="dev Redis not reachable")
@pytest.mark.asyncio
@pytest.mark.parametrize("decode", [True, False])
async def test_on_the_real_dev_redis(decode):
    import redis.asyncio as aioredis

    redis = aioredis.from_url("redis://localhost:16379/0", decode_responses=decode)
    bloom = _bloom(redis, bank=f"test-{uuid.uuid4().hex[:8]}")
    try:
        await bloom.initialize()
        await bloom.add_bulk(["000010", "000011"])
        assert await bloom.check_serial("000011") is True
        assert await bloom.check_serial("000012") is False
    finally:
        await bloom.clear()
        await redis.aclose()
