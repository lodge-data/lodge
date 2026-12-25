"""Coordinate a cacheable read fill between API processes through a short lease."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from dataclasses import dataclass

import redis
import redis.asyncio as async_redis
from fastapi import Response
from starlette.background import BackgroundTask

from backend.api.ontology.read_budget import READ_BUDGET_SECONDS
from backend.config import settings
from backend.modules.ontology.read_cache import store

logger = logging.getLogger(__name__)
# A fill can run for the entire read budget and then store its response. A
# shorter lease lets another process start the same expensive read while the
# first one is still running. Crashed owners still expire after this bound.
_LEASE_SECONDS = int(READ_BUDGET_SECONDS) + 10
_POLL_SECONDS = 0.1


class WaitUnavailable(Exception):
    """The remote fill cannot be observed; ask the caller to retry."""


@dataclass(frozen=True)
class Lease:
    key: str
    token: str | None  # None means another process owns the lease.


def claim(identity: str, fence: str, *, seconds: int = _LEASE_SECONDS) -> Lease | None:
    """Claim a fill, report an existing owner, or bypass coordination on Redis failure."""
    if store._tripped():
        return None
    digest = hashlib.sha256(f"{identity}\0{fence}".encode()).hexdigest()
    key = f"{store._PREFIX}:page-fill:{digest}"
    token = secrets.token_hex(16)
    try:
        acquired = store.write_client().set(key, token, nx=True, ex=seconds)
        return Lease(key, token if acquired else None)
    except redis.RedisError:
        logger.warning("Page fill coordination unavailable", exc_info=True)
        return None


def release(lease: Lease) -> None:
    """Release only our own lease; an expired lease may already have a new owner."""
    if lease.token is None:
        return
    try:
        with store.write_client().pipeline() as pipeline:
            pipeline.watch(lease.key)
            if pipeline.get(lease.key) != lease.token.encode():
                pipeline.unwatch()
                return
            pipeline.multi()
            pipeline.delete(lease.key)
            pipeline.execute()
    except redis.WatchError:
        return
    except redis.RedisError:
        logger.warning("Page fill lease release failed", exc_info=True)


async def wait_until_released(key: str) -> None:
    """Wait without a database session or a worker thread; failure is a cache miss."""
    client = async_redis.Redis.from_url(
        settings.redis_url,
        decode_responses=False,
        socket_connect_timeout=0.2,
        socket_timeout=2.0,
    )
    try:
        while await client.exists(key):
            await asyncio.sleep(_POLL_SECONDS)
    except redis.RedisError as exc:
        logger.warning("Page fill wait unavailable", exc_info=True)
        raise WaitUnavailable from exc
    finally:
        try:
            await client.aclose()
        except redis.RedisError:
            logger.warning("Page fill wait connection could not close", exc_info=True)


def release_after_response(response: Response, lease: Lease) -> bool:
    """Keep ownership until the existing after-response cache write has finished."""
    background = response.background
    if background is None:
        return False

    async def finish() -> None:
        try:
            await background()
        finally:
            import anyio.to_thread

            await anyio.to_thread.run_sync(release, lease)

    response.background = BackgroundTask(finish)
    return True
