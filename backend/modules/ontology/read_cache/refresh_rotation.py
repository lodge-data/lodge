"""Bounded round-robin selection of recently used read-cache entries."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, cast

import redis

from backend.modules.ontology.read_cache import store

logger = logging.getLogger(__name__)
_ROTATION_TTL_SECONDS = 86_400
_WINDOW_CURSOR = f"{store._PREFIX}:refresh-window"


def _rotation_key(scope: str) -> str:
    return f"{store._PREFIX}:refresh-rotation:{scope}"


def _completed_key(generation: int) -> str:
    return f"{store._PREFIX}:refresh-completed:{generation}"


def current_window() -> int | None:
    """The current scan cursor, or None when Redis cannot be read."""
    if store._tripped():
        return None
    try:
        raw = cast(bytes | None, store.write_client().get(_WINDOW_CURSOR))
        value = int(raw) if raw is not None else 0
        if value < 0:
            raise ValueError("negative refresh cursor")
        return value
    except (redis.RedisError, ValueError):
        logger.warning("Read cache refresh cursor unavailable", exc_info=True)
        return None


def completed_groups(generation: int) -> set[str] | None:
    """Project scopes queued on this pass, or None on Redis failure."""
    try:
        values = cast(set[bytes], store.write_client().smembers(_completed_key(generation)))
        return {value.decode() for value in values}
    except (redis.RedisError, UnicodeDecodeError):
        logger.warning("Read cache refresh progress unavailable", exc_info=True)
        return None


def mark_completed(generation: int, scopes: list[str]) -> bool:
    """Remember successfully queued groups for this pass; the set always expires."""
    if not scopes:
        return True
    try:
        key = _completed_key(generation)
        pipeline = store.write_client().pipeline(transaction=True)
        pipeline.sadd(key, *scopes)
        pipeline.expire(key, _ROTATION_TTL_SECONDS)
        pipeline.execute()
        return True
    except redis.RedisError:
        logger.warning("Read cache refresh progress could not be stored", exc_info=True)
        return False


def advance_window(expected: int) -> bool:
    """Advance once after this window's groups were queued, even across schedulers."""
    try:
        with store.write_client().pipeline() as pipeline:
            pipeline.watch(_WINDOW_CURSOR)
            raw = cast(bytes | None, pipeline.get(_WINDOW_CURSOR))
            if (int(raw) if raw is not None else 0) != expected:
                pipeline.unwatch()
                return False
            pipeline.multi()
            pipeline.set(_WINDOW_CURSOR, str(expected + 1), ex=_ROTATION_TTL_SECONDS)
            pipeline.delete(_completed_key(expected))
            pipeline.execute()
            return True
    except redis.WatchError:
        return False
    except (redis.RedisError, ValueError):
        logger.warning("Read cache refresh cursor could not advance", exc_info=True)
        return False


def next_rotation(scope: str) -> int | None:
    """Advance one bounded scheduler cursor; Redis failure keeps the old selection."""
    if store._tripped():
        return None
    try:
        key = _rotation_key(scope)
        pipeline = store.write_client().pipeline(transaction=True)
        pipeline.incr(key)
        pipeline.expire(key, _ROTATION_TTL_SECONDS)
        count, _ = pipeline.execute()
        return int(count) - 1
    except redis.RedisError:
        logger.warning("Read cache refresh rotation unavailable", exc_info=True)
        return None


def rotation_position(scope: str) -> int | None:
    """Read a group's next batch without advancing it before enqueue succeeds."""
    if store._tripped():
        return None
    try:
        raw = cast(bytes | None, store.write_client().get(_rotation_key(scope)))
        return int(raw) if raw is not None else 0
    except (redis.RedisError, ValueError):
        logger.warning("Read cache refresh rotation unavailable", exc_info=True)
        return None


def recent_specs(
    *, within_seconds: int, limit: int, rotation: int | None = None
) -> tuple[list[dict[str, Any]], int]:
    """Read one recent rank window and its index, without scanning earlier ranks.

    With no rotation, retain the ordinary most-recent-first read. A rotating
    scheduler visits each bounded rank window in turn. The score is checked
    again because touches and evictions may race the count and range reads.
    """
    if limit <= 0 or store._tripped():
        return [], -1
    client = store.write_client()
    cutoff = time.time() - within_seconds
    window = 0
    try:
        if rotation is None:
            members = cast(
                list[bytes],
                client.zrevrangebyscore(store._LRU_KEY, "+inf", cutoff, start=0, num=limit),
            )
        else:
            count = cast(int, client.zcount(store._LRU_KEY, cutoff, "+inf"))
            if not count:
                return [], -1
            window = rotation % ((count + limit - 1) // limit)
            start = window * limit
            scored = cast(
                list[tuple[bytes, float]],
                client.zrevrange(store._LRU_KEY, start, start + limit - 1, withscores=True),
            )
            members = [member for member, score in scored if score >= cutoff]
        if not members:
            return [], window
        pipeline = client.pipeline(transaction=False)
        for member in members:
            pipeline.get(store._spec_key(member.decode()))
            pipeline.exists(store._failure_key(member.decode()))
        results = pipeline.execute()
    except redis.RedisError:
        logger.warning("Read cache refresh candidates unavailable", exc_info=True)
        return [], -1
    specs: list[dict[str, Any]] = []
    for index, member in enumerate(members):
        raw, failed = results[2 * index], results[2 * index + 1]
        if not raw or failed:
            continue
        try:
            spec = json.loads(raw)
        except ValueError:
            logger.warning("Read cache spec unreadable", exc_info=True)
            continue
        specs.append({**spec, "identity": member.decode()})
    return specs, window


__all__ = [
    "advance_window",
    "completed_groups",
    "current_window",
    "mark_completed",
    "next_rotation",
    "recent_specs",
    "rotation_position",
]
