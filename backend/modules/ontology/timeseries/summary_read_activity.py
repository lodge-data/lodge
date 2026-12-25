"""Link cached cohort responses to the summary shape that supplied them."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

import redis

from backend.config import settings
from backend.modules.ontology.timeseries.summary_cache_storage import cache_client
from backend.modules.ontology.timeseries.summary_subset_index import (
    LAST_READ_INDEX,
    REGISTRY_PREFIX,
)

logger = logging.getLogger(__name__)
_PREFIX = f"{REGISTRY_PREFIX}:response:"
_NO_SHAPE = "-"
_INDEX = f"{REGISTRY_PREFIX}:response-index"
_MAX_ASSOCIATIONS = 4096


@dataclass
class _Activity:
    identities: tuple[str, ...]
    shape_id: str | None = None


_current: ContextVar[_Activity | None] = ContextVar("summary_response_activity", default=None)


@contextmanager
def record_response_shapes(identities: Sequence[str]) -> Iterator[None]:
    """Associate successful cached-response computations with their backing shape."""
    activity = _Activity(tuple(dict.fromkeys(identity for identity in identities if identity)))
    token = _current.set(activity)
    try:
        yield
    except BaseException:
        raise
    else:
        if activity.identities:
            try:
                pipeline = cache_client().pipeline(transaction=False)
                for identity in activity.identities:
                    pipeline.eval(
                        _SET,
                        2,
                        _PREFIX + identity,
                        _INDEX,
                        activity.shape_id or _NO_SHAPE,
                        str(time.time()),
                        str(settings.read_cache_ttl_seconds),
                        _PREFIX,
                        str(_MAX_ASSOCIATIONS),
                        identity,
                    )
                pipeline.execute()
            except redis.RedisError:
                logger.warning("Summary response activity could not be recorded", exc_info=True)
    finally:
        _current.reset(token)


def note_shape(shape_id: str) -> None:
    activity = _current.get()
    if activity is not None:
        activity.shape_id = shape_id


# Only these small, derived associations are evicted; summary data and broker
# keys are never candidates. The index bounds orphaned associations as well.
_PRUNE = """
redis.call('expire', idx, tonumber(ARGV[3]) * 2)
local excess = redis.call('zcard', idx) - tonumber(ARGV[5])
if excess > 0 then
  local victims = redis.call('zrange', idx, 0, excess - 1)
  for _, victim in ipairs(victims) do
    redis.call('del', ARGV[4] .. victim)
    redis.call('zrem', idx, victim)
  end
end
"""
_SET = (
    """
local idx = KEYS[2]
redis.call('set', KEYS[1], ARGV[1], 'EX', ARGV[3])
redis.call('zadd', idx, ARGV[2], ARGV[6])
"""
    + _PRUNE
)
_TOUCH = (
    """
local shape = redis.call('get', KEYS[1])
if not shape then return 0 end
if shape ~= ARGV[1] then
  if not redis.call('zscore', KEYS[2], shape) then return 0 end
  redis.call('zadd', KEYS[2], 'XX', ARGV[2], shape)
end
local idx = KEYS[3]
redis.call('expire', KEYS[1], ARGV[3])
redis.call('zadd', idx, ARGV[2], ARGV[6])
if KEYS[4] ~= KEYS[1] then
  redis.call('set', KEYS[4], shape, 'EX', ARGV[3])
  redis.call('zadd', idx, ARGV[2], ARGV[7])
end
"""
    + _PRUNE
    + "\nreturn 1"
)


def touch_cached_shape(identity: str, *, mirror_identity: str = "") -> bool | None:
    """Touch a cache hit's backing shape; None means activity Redis is unavailable."""
    if not identity:
        return False
    try:
        return bool(
            cache_client().eval(
                _TOUCH,
                4,
                _PREFIX + identity,
                LAST_READ_INDEX,
                _INDEX,
                _PREFIX + (mirror_identity or identity),
                _NO_SHAPE,
                str(time.time()),
                str(settings.read_cache_ttl_seconds),
                _PREFIX,
                str(_MAX_ASSOCIATIONS),
                identity,
                mirror_identity or identity,
            )
        )
    except (OSError, redis.RedisError):
        logger.warning("Summary response activity unavailable", exc_info=True)
        return None
