from __future__ import annotations

import pytest

from backend.scripts.ops.migrate_redis import migrate_database


class FakeRedis:
    def __init__(self, values: dict[bytes, tuple[bytes, int]] | None = None) -> None:
        self.values = dict(values or {})

    def ping(self) -> bool:
        return True

    def dbsize(self) -> int:
        return len(self.values)

    def delete(self, *keys: bytes) -> int:
        deleted = 0
        for key in keys:
            if key in self.values:
                del self.values[key]
                deleted += 1
        return deleted

    def scan_iter(self, *, match: str = "*") -> object:
        assert match == "*"
        return iter(tuple(self.values))

    def dump(self, key: bytes) -> bytes | None:
        value = self.values.get(key)
        return value[0] if value else None

    def type(self, key: bytes) -> bytes:
        return b"string" if key in self.values else b"none"

    def get(self, key: bytes) -> bytes | None:
        value = self.values.get(key)
        return value[0] if value else None

    def hgetall(self, key: bytes) -> dict[bytes, bytes]:
        raise AssertionError("not a hash")

    def lrange(self, key: bytes, start: int, end: int) -> list[bytes]:
        raise AssertionError("not a list")

    def smembers(self, key: bytes) -> set[bytes]:
        raise AssertionError("not a set")

    def zrange(self, key: bytes, start: int, end: int, *, withscores: bool) -> list[object]:
        raise AssertionError("not a sorted set")

    def xrange(self, key: bytes) -> list[tuple[bytes, dict[bytes, bytes]]]:
        raise AssertionError("not a stream")

    def pttl(self, key: bytes) -> int:
        value = self.values.get(key)
        return value[1] if value else -2

    def restore(self, key: bytes, ttl: int, value: bytes, *, replace: bool = False) -> object:
        assert replace is False
        if key in self.values:
            raise RuntimeError("busy key")
        self.values[key] = (value, ttl if ttl else -1)
        return True


def test_migrate_database_preserves_values_and_expiry() -> None:
    source = FakeRedis({b"durable": (b"payload-a", -1), b"expiring": (b"payload-b", 9000)})
    target = FakeRedis()

    result = migrate_database(source, target)

    assert result.key_count == 2
    assert result.payload_bytes == len(b"payload-a") + len(b"payload-b")
    assert target.values == source.values


def test_migrate_database_refuses_nonempty_target() -> None:
    with pytest.raises(RuntimeError, match="must be empty"):
        migrate_database(FakeRedis({b"source": (b"a", -1)}), FakeRedis({b"target": (b"b", -1)}))


def test_migrate_database_discards_only_the_bootstrap_heartbeat() -> None:
    target = FakeRedis({b"dramatiq:__heartbeats__": (b"stale", -1)})

    result = migrate_database(
        FakeRedis({b"source": (b"a", -1)}),
        target,
        discard_stale_heartbeat=True,
    )

    assert result.key_count == 1
    assert target.values == {b"source": (b"a", -1)}


def test_migrate_database_never_discards_heartbeat_beside_other_data() -> None:
    target = FakeRedis(
        {
            b"dramatiq:__heartbeats__": (b"stale", -1),
            b"existing": (b"must-stay", -1),
        }
    )

    with pytest.raises(RuntimeError, match="must be empty"):
        migrate_database(FakeRedis(), target, discard_stale_heartbeat=True)

    assert target.dbsize() == 2


def test_migrate_database_detects_verification_corruption() -> None:
    class CorruptingRedis(FakeRedis):
        def restore(self, key: bytes, ttl: int, value: bytes, *, replace: bool = False) -> object:
            return super().restore(key, ttl, b"corrupted", replace=replace)

    with pytest.raises(RuntimeError, match="verification failed"):
        migrate_database(FakeRedis({b"source": (b"a", -1)}), CorruptingRedis())


def test_migrate_database_ignores_server_specific_dump_encoding() -> None:
    class DifferentDumpRedis(FakeRedis):
        def dump(self, key: bytes) -> bytes | None:
            value = super().dump(key)
            return b"different-rdb-encoding:" + value if value is not None else None

    source = FakeRedis({b"source": (b"same-logical-value", -1)})
    target = DifferentDumpRedis()

    result = migrate_database(source, target)

    assert result.key_count == 1
    assert target.get(b"source") == b"same-logical-value"
