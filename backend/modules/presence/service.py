"""Presence service implementation."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import redis

from backend.core.project_branches.namespace import branch_mutable_key

# Every active viewer heartbeats at this TTL.
# Frontend heartbeats every 15 s; a 45 s TTL means three consecutive
# misses before a viewer's field is considered stale.
_VIEWER_TTL_SECONDS = 45
# Maximum viewers returned (anti-enumeration + memory bound).
_MAX_VIEWERS = 50

_KEY_PREFIX = "lodge:presence"
_STALE_THRESHOLD = timedelta(seconds=_VIEWER_TTL_SECONDS)


def _key(kind: str, asset_id: uuid.UUID) -> str:
    return branch_mutable_key(_KEY_PREFIX, kind, asset_id)


@dataclass(frozen=True)
class PresenceEntry:
    user_id: uuid.UUID
    display_name: str
    avatar_url: Optional[str]
    last_seen_at: datetime


def heartbeat(
    redis_client: redis.Redis,
    *,
    kind: str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    display_name: str,
    avatar_url: Optional[str] = None,
) -> None:
    """Record or refresh a viewer's presence on an asset.

    Stores ``last_seen_at`` as the current UTC timestamp so
    :func:`list_viewers` can filter truly stale fields even when
    other viewers are still heartbeating (the key-level TTL alone
    cannot evict individual departed viewers in a multi-viewer hash).
    """
    key = _key(kind, asset_id)
    payload = json.dumps(
        {
            "display_name": display_name,
            "avatar_url": avatar_url,
            "last_seen_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    pipe = redis_client.pipeline()
    pipe.hset(key, str(user_id), payload)
    # Key TTL: auto-clean the entire hash when ALL viewers are gone.
    # Per-field staleness is handled in list_viewers.
    pipe.expire(key, _VIEWER_TTL_SECONDS)
    pipe.execute()


def leave(
    redis_client: redis.Redis,
    *,
    kind: str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    """Remove a specific viewer from the hash.

    Idempotent — deleting a non-existent field is a no-op.
    """
    key = _key(kind, asset_id)
    redis_client.hdel(key, str(user_id))


def list_viewers(
    redis_client: redis.Redis,
    *,
    kind: str,
    asset_id: uuid.UUID,
) -> list[PresenceEntry]:
    """Return viewers whose ``last_seen_at`` is within the staleness window.

    Each entry is only returned if its ``last_seen_at`` timestamp is
    within the last ``_VIEWER_TTL_SECONDS`` seconds.  This correctly
    handles the multi-viewer case where the key-level TTL is extended
    by any active heartbeater — departed viewers are still filtered
    out by their stale ``last_seen_at``, not by key expiry.

    Returns at most ``_MAX_VIEWERS`` entries, newest-first.
    Corrupt JSON entries are silently skipped.
    """
    key = _key(kind, asset_id)
    raw = redis_client.hgetall(key)
    if not raw:
        return []

    now = datetime.now(timezone.utc)
    cutoff = now - _STALE_THRESHOLD
    entries: list[PresenceEntry] = []

    for uid_bytes, payload_bytes in raw.items():
        try:
            uid = uuid.UUID(uid_bytes.decode() if isinstance(uid_bytes, bytes) else uid_bytes)
            data = json.loads(payload_bytes)
            last_seen_at = datetime.fromisoformat(data["last_seen_at"])
            # Naive timestamps (stored pre-fix) are coerced to UTC.
            if last_seen_at.tzinfo is None:
                last_seen_at = last_seen_at.replace(tzinfo=timezone.utc)
            if last_seen_at < cutoff:
                continue  # stale — heartbeat has expired
            entries.append(
                PresenceEntry(
                    user_id=uid,
                    display_name=data.get("display_name", ""),
                    avatar_url=data.get("avatar_url"),
                    last_seen_at=last_seen_at,
                )
            )
        except Exception:  # noqa: BLE001 — skip corrupt fields
            continue

    entries.sort(key=lambda e: e.last_seen_at, reverse=True)
    return entries[:_MAX_VIEWERS]
