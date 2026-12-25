"""Atomic worker admission primitives for restart-safe fleet rollouts.

A lease scan followed by a deployment update has a check-to-claim race. These
Redis operations close it: a worker atomically observes no rollout pause and
registers its admitted message, while the deployer atomically installs the
pause before checking admitted leases. Exactly one side wins.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from enum import IntEnum
from typing import Protocol, cast

PAUSE_TTL_SECONDS = 3600
ADMISSION_TTL_SECONDS = 90
ADMISSION_REFRESH_SECONDS = 30.0
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")

_ACQUIRE_ADMISSION = """
if redis.call('exists', KEYS[2]) == 1 then
  return -1
end
if redis.call('exists', KEYS[1]) == 1 then
  return 0
end
redis.call('set', KEYS[2], ARGV[1], 'EX', ARGV[2])
return 1
"""

_RELEASE_OWNED_KEY = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""

_RENEW_OWNED_KEY = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


class RedisCommands(Protocol):
    def eval(self, script: str, numkeys: int, *keys_and_args: object) -> object: ...

    def set(self, name: str, value: str, *, nx: bool, ex: int) -> object: ...

    def scan_iter(self, *, match: str) -> Iterable[object]: ...


class MessageAdmissionDecision(IntEnum):
    DUPLICATE = -1
    PAUSED = 0
    ADMITTED = 1


def _validated_name(value: str, *, field: str) -> str:
    if not _SAFE_NAME.fullmatch(value):
        raise ValueError(f"{field} must contain only letters, numbers, dot, underscore, or dash")
    return value


def pause_key(fence: str) -> str:
    return f"worker:admission:{{{_validated_name(fence, field='fence')}}}:paused"


def admitted_key(fence: str, admission_id: str) -> str:
    return (
        f"worker:admission:{{{_validated_name(fence, field='fence')}}}:admitted:"
        f"{_validated_name(admission_id, field='admission_id')}"
    )


def acquire_rollout_pause(
    client: RedisCommands,
    *,
    fence: str,
    token: str,
    ttl_seconds: int = PAUSE_TTL_SECONDS,
) -> bool:
    """Install one owner-scoped rollout pause without replacing another."""

    return bool(client.set(pause_key(fence), token, nx=True, ex=ttl_seconds))


def release_rollout_pause(client: RedisCommands, *, fence: str, token: str) -> bool:
    """Release the pause only when ``token`` still owns it."""

    return bool(client.eval(_RELEASE_OWNED_KEY, 1, pause_key(fence), token))


def renew_rollout_pause(
    client: RedisCommands,
    *,
    fence: str,
    token: str,
    ttl_seconds: int = PAUSE_TTL_SECONDS,
) -> bool:
    """Extend a rollout pause only while ``token`` still owns it."""

    return bool(client.eval(_RENEW_OWNED_KEY, 1, pause_key(fence), token, ttl_seconds))


def acquire_message_admission(
    client: RedisCommands,
    *,
    fence: str,
    admission_id: str,
    token: str,
    ttl_seconds: int = ADMISSION_TTL_SECONDS,
) -> bool:
    """Atomically admit a message; preserve the legacy boolean interface."""

    return (
        message_admission_decision(
            client,
            fence=fence,
            admission_id=admission_id,
            token=token,
            ttl_seconds=ttl_seconds,
        )
        is MessageAdmissionDecision.ADMITTED
    )


def message_admission_decision(
    client: RedisCommands,
    *,
    fence: str,
    admission_id: str,
    token: str,
    ttl_seconds: int = ADMISSION_TTL_SECONDS,
) -> MessageAdmissionDecision:
    """Atomically distinguish admission, rollout pause, and duplicate ownership."""

    result = cast(
        int,
        client.eval(
            _ACQUIRE_ADMISSION,
            2,
            pause_key(fence),
            admitted_key(fence, admission_id),
            token,
            ttl_seconds,
        ),
    )
    return MessageAdmissionDecision(result)


def renew_message_admission(
    client: RedisCommands,
    *,
    fence: str,
    admission_id: str,
    token: str,
    ttl_seconds: int = ADMISSION_TTL_SECONDS,
) -> bool:
    return bool(
        client.eval(
            _RENEW_OWNED_KEY,
            1,
            admitted_key(fence, admission_id),
            token,
            ttl_seconds,
        )
    )


def restore_message_admission(
    client: RedisCommands,
    *,
    fence: str,
    admission_id: str,
    token: str,
    ttl_seconds: int = ADMISSION_TTL_SECONDS,
) -> bool:
    """Restore an expired lease for work that is already executing."""

    return bool(
        client.set(
            admitted_key(fence, admission_id),
            token,
            nx=True,
            ex=ttl_seconds,
        )
    )


def release_message_admission(
    client: RedisCommands,
    *,
    fence: str,
    admission_id: str,
    token: str,
) -> bool:
    return bool(
        client.eval(
            _RELEASE_OWNED_KEY,
            1,
            admitted_key(fence, admission_id),
            token,
        )
    )


def fleet_is_clear(client: RedisCommands, *, fence: str, include_jobs: bool = True) -> bool:
    """Check this fence's admissions and, by default, global long-job leases."""

    patterns = [f"worker:admission:{{{_validated_name(fence, field='fence')}}}:admitted:*"]
    if include_jobs:
        patterns.append("job:active:*")
    return not any(next(iter(client.scan_iter(match=pattern)), None) for pattern in patterns)


def _redis_client():
    import redis

    from backend.config import settings

    return redis.Redis.from_url(settings.redis_url)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Own, renew, or release a worker rollout pause")
    parser.add_argument("command", choices=("acquire", "check-clear", "release", "renew"))
    parser.add_argument("--fence", required=True)
    parser.add_argument("--token")
    parser.add_argument("--admissions-only", action="store_true")
    args = parser.parse_args(argv)
    if args.admissions_only and args.command != "check-clear":
        parser.error("--admissions-only applies only to check-clear")

    try:
        client = _redis_client()
        if args.command == "check-clear":
            if not fleet_is_clear(client, fence=args.fence, include_jobs=not args.admissions_only):
                return 3
        elif not args.token:
            parser.error(f"{args.command} requires --token")
        elif args.command == "acquire":
            if not acquire_rollout_pause(client, fence=args.fence, token=args.token):
                print("worker rollout pause already owned", file=sys.stderr)
                return 2
        elif args.command == "renew":
            if not renew_rollout_pause(client, fence=args.fence, token=args.token):
                print("worker rollout pause ownership lost", file=sys.stderr)
                return 2
        else:
            release_rollout_pause(client, fence=args.fence, token=args.token)
    except Exception as exc:  # noqa: BLE001 - CLI must fail closed on Redis errors
        print(f"worker rollout pause failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ADMISSION_REFRESH_SECONDS",
    "ADMISSION_TTL_SECONDS",
    "MessageAdmissionDecision",
    "PAUSE_TTL_SECONDS",
    "acquire_message_admission",
    "acquire_rollout_pause",
    "admitted_key",
    "fleet_is_clear",
    "message_admission_decision",
    "pause_key",
    "release_message_admission",
    "release_rollout_pause",
    "restore_message_admission",
    "renew_message_admission",
    "renew_rollout_pause",
]
