"""Copy one quiesced Redis database without dropping durable queue state."""

from __future__ import annotations

import argparse
import os
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, cast

import redis


class RedisMigrationClient(Protocol):
    def dbsize(self) -> int: ...
    def delete(self, *keys: bytes) -> int: ...
    def dump(self, key: bytes) -> bytes | None: ...
    def get(self, key: bytes) -> bytes | None: ...
    def hgetall(self, key: bytes) -> dict[bytes, bytes]: ...
    def lrange(self, key: bytes, start: int, end: int) -> list[bytes]: ...
    def ping(self) -> bool: ...
    def pttl(self, key: bytes) -> int: ...
    def restore(self, key: bytes, ttl: int, value: bytes, *, replace: bool = False) -> object: ...
    def scan_iter(self, *, match: str = "*") -> Iterable[bytes]: ...
    def smembers(self, key: bytes) -> set[bytes]: ...
    def type(self, key: bytes) -> bytes: ...
    def xrange(self, key: bytes) -> list[tuple[bytes, dict[bytes, bytes]]]: ...
    def zrange(self, key: bytes, start: int, end: int, *, withscores: bool) -> list[object]: ...


@dataclass(frozen=True)
class MigrationResult:
    key_count: int
    payload_bytes: int


def _logical_value(client: RedisMigrationClient, key: bytes) -> object:
    """Read a value without relying on server-specific RDB serialization."""

    key_type = client.type(key)
    if key_type == b"string":
        return key_type, client.get(key)
    if key_type == b"hash":
        return key_type, client.hgetall(key)
    if key_type == b"list":
        return key_type, client.lrange(key, 0, -1)
    if key_type == b"set":
        return key_type, client.smembers(key)
    if key_type == b"zset":
        return key_type, client.zrange(key, 0, -1, withscores=True)
    if key_type == b"stream":
        return key_type, client.xrange(key)
    raise RuntimeError(f"unsupported Redis value type {key_type!r} for key {key!r}")


def migrate_database(
    source: RedisMigrationClient,
    target: RedisMigrationClient,
    *,
    discard_stale_heartbeat: bool = False,
) -> MigrationResult:
    """Copy every key and verify the serialized value before returning."""

    source.ping()
    target.ping()
    if discard_stale_heartbeat and target.dbsize() == 1:
        target_keys = {bytes(key) for key in target.scan_iter(match="*")}
        if target_keys == {b"dramatiq:__heartbeats__"}:
            target.delete(b"dramatiq:__heartbeats__")
    if target.dbsize() != 0:
        raise RuntimeError("target Redis database must be empty before migration")

    copied_keys: set[bytes] = set()
    payload_bytes = 0
    for raw_key in source.scan_iter(match="*"):
        key = bytes(raw_key)
        payload = source.dump(key)
        if payload is None:
            raise RuntimeError(f"source key disappeared during quiesced migration: {key!r}")
        ttl = source.pttl(key)
        if ttl == -2:
            raise RuntimeError(f"source key expired during quiesced migration: {key!r}")
        expected_value = _logical_value(source, key)
        restore_ttl = max(ttl, 0)
        target.restore(key, restore_ttl, payload, replace=False)
        if _logical_value(target, key) != expected_value:
            raise RuntimeError(f"Redis migration verification failed for key {key!r}")
        copied_keys.add(key)
        payload_bytes += len(payload)

    if target.dbsize() != len(copied_keys):
        raise RuntimeError(
            f"Redis migration count mismatch: copied={len(copied_keys)} target={target.dbsize()}"
        )
    return MigrationResult(key_count=len(copied_keys), payload_bytes=payload_bytes)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-env", default="LODGE_REDIS_URL")
    parser.add_argument("--target-env", default="LODGE_REDIS_MIGRATION_TARGET_URL")
    parser.add_argument("--discard-stale-heartbeat", action="store_true")
    args = parser.parse_args()
    source_url = os.environ.get(args.source_env, "").strip()
    target_url = os.environ.get(args.target_env, "").strip()
    if not source_url or not target_url:
        raise SystemExit(f"{args.source_env} and {args.target_env} must both be set")
    if source_url == target_url:
        raise SystemExit("source and target Redis URLs must differ")
    result = migrate_database(
        cast(RedisMigrationClient, redis.Redis.from_url(source_url)),
        cast(RedisMigrationClient, redis.Redis.from_url(target_url)),
        discard_stale_heartbeat=args.discard_stale_heartbeat,
    )
    print(f"migrated and verified {result.key_count} keys ({result.payload_bytes} bytes)")


if __name__ == "__main__":
    main()
