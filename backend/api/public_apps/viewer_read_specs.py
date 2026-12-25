"""Remember which hosted-app reads each publication's viewers made, so they can be warmed.

Every stored or hit read of the viewer read cache (``viewer_read_cache``) records
its *warm spec*: the read, the publication, the project, the viewer and the
normalized request. A publication keeps its most recently used specs in a sorted
set keyed by cache identity; the warmer (``viewer_read_warm``) recomputes them
for the same viewer, and forgets the ones a deploy or republish has replaced.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Iterable, Mapping
from typing import Any, cast

import redis

from backend.config import settings
from backend.modules.ontology.read_cache import store

logger = logging.getLogger(__name__)

_SPEC_PREFIX = "lodge:pubread:v1"
#: Most warm specs one publication keeps; the least recently read are dropped.
MAX_SPECS_PER_PUBLICATION = 500
PUBLICATIONS_KEY = f"{_SPEC_PREFIX}:publications"


def _spec_key(identity: str) -> str:
    return f"{_SPEC_PREFIX}:spec:{identity}"


def _recent_key(publication_id: str) -> str:
    return f"{_SPEC_PREFIX}:recent:{publication_id}"


def record_use(identity: str, spec: Mapping[str, Any]) -> None:
    """Mark the read recently used and keep its warm spec. Never fails a request."""

    store.touch(identity)
    publication = str(spec["publication_id"])
    ttl = settings.read_cache_ttl_seconds
    now = time.time()
    try:
        pipeline = store.write_client().pipeline(transaction=False)
        pipeline.set(_spec_key(identity), json.dumps(spec, sort_keys=True), ex=ttl)
        pipeline.zadd(_recent_key(publication), {identity: now})
        pipeline.zremrangebyrank(_recent_key(publication), 0, -MAX_SPECS_PER_PUBLICATION - 1)
        pipeline.expire(_recent_key(publication), ttl)
        pipeline.zadd(PUBLICATIONS_KEY, {publication: now})
        pipeline.expire(PUBLICATIONS_KEY, ttl)
        pipeline.execute()
    except redis.RedisError:
        logger.warning("Hosted-app read warm spec not recorded", exc_info=True)


def recent_publications(*, within_seconds: int) -> list[uuid.UUID]:
    """Publications read within ``within_seconds``, most recent first."""

    try:
        members = cast(
            list[bytes],
            store.write_client().zrevrangebyscore(
                PUBLICATIONS_KEY, "+inf", time.time() - within_seconds
            ),
        )
    except redis.RedisError:
        logger.warning("Hosted-app warm candidates unavailable", exc_info=True)
        return []
    return [uuid.UUID(member.decode()) for member in members]


def read_within(publication_id: uuid.UUID, *, seconds: int) -> bool:
    """Whether the publication was read within ``seconds``."""

    try:
        score = cast(
            float | None, store.write_client().zscore(PUBLICATIONS_KEY, str(publication_id))
        )
    except redis.RedisError:
        logger.warning("Hosted-app warm recency unavailable", exc_info=True)
        return False
    return score is not None and score >= time.time() - seconds


def recent_specs(publication_id: uuid.UUID, *, within_seconds: int, limit: int) -> list[dict]:
    """Warm specs of the publication's reads used within ``within_seconds``, most recent first.

    Each carries its cache ``identity``. A read whose warm failed recently is left
    out until its backoff (``store.mark_refresh_failed``) lapses.
    """

    client = store.write_client()
    try:
        identities = cast(
            list[bytes],
            client.zrevrangebyscore(
                _recent_key(str(publication_id)),
                "+inf",
                time.time() - within_seconds,
                start=0,
                num=limit,
            ),
        )
        if not identities:
            return []
        pipeline = client.pipeline(transaction=False)
        for identity in identities:
            pipeline.get(_spec_key(identity.decode()))
            pipeline.exists(store._failure_key(identity.decode()))
        results = pipeline.execute()
    except redis.RedisError:
        logger.warning("Hosted-app warm specs unavailable", exc_info=True)
        return []
    specs = []
    for index, identity in enumerate(identities):
        value, failed = results[2 * index], results[2 * index + 1]
        if value is None or failed:
            continue
        try:
            specs.append({**json.loads(value), "identity": identity.decode()})
        except ValueError:
            logger.warning("Hosted-app warm spec unreadable", exc_info=True)
    return specs


def forget_specs(publication_id: uuid.UUID, identities: Iterable[str]) -> None:
    """Drop warm specs whose identity no request can produce any more.

    A deploy or republish gives every read a new identity; the old spec would
    otherwise be warmed again under the new one, once per old identity.
    """

    identities = list(identities)
    if not identities:
        return
    try:
        pipeline = store.write_client().pipeline(transaction=False)
        pipeline.zrem(_recent_key(str(publication_id)), *identities)
        pipeline.unlink(*(_spec_key(identity) for identity in identities))
        pipeline.execute()
    except redis.RedisError:
        logger.warning("Hosted-app superseded warm specs not dropped", exc_info=True)


__all__ = [
    "MAX_SPECS_PER_PUBLICATION",
    "PUBLICATIONS_KEY",
    "forget_specs",
    "read_within",
    "recent_publications",
    "recent_specs",
    "record_use",
]
