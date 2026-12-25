"""Token-owned, renewable leases for summary worker execution."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Sequence

import redis

logger = logging.getLogger(__name__)
LEASE_SECONDS = 90
RENEW_SECONDS = 25

_ACQUIRE = """
if redis.call('set', KEYS[1], ARGV[1], 'NX', 'EX', ARGV[2]) then
  for i = 2, #KEYS do
    if redis.call('exists', KEYS[i]) == 1 then redis.call('expire', KEYS[i], ARGV[2]) end
  end
  return 1
end
return 0
"""
_RENEW = """
if redis.call('get', KEYS[1]) ~= ARGV[1] then return 0 end
for i = 1, #KEYS do
  if redis.call('exists', KEYS[i]) == 1 then redis.call('expire', KEYS[i], ARGV[2]) end
end
return 1
"""
_RELEASE = """
if redis.call('get', KEYS[1]) ~= ARGV[1] then return 0 end
for i = 1, #KEYS do redis.call('del', KEYS[i]) end
return 1
"""
_OWNED = "return redis.call('get', KEYS[1]) == ARGV[1] and 1 or 0"
_PUBLISH = """
if redis.call('get', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('set', KEYS[2], ARGV[2], 'EX', ARGV[3])
return 1
"""


class SummaryWorkerLease:
    """Keep one owner alive; a lost owner cannot publish or delete its successor."""

    def __init__(
        self, client: redis.Redis, key: str, *, companion_keys: Sequence[str] = (),
        token: str | None = None,
    ):
        self.client = client
        self.keys = (key, *companion_keys)
        self.token = token if token is not None else uuid.uuid4().hex
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread: threading.Thread | None = None

    def acquire(self) -> bool:
        if not self.client.eval(
            _ACQUIRE, len(self.keys), *self.keys, self.token, str(LEASE_SECONDS)
        ):
            return False
        self._start()
        return True

    def adopt(self) -> bool:
        """Take over renewal of a producer's existing token without changing ownership."""
        if not self.client.eval(_RENEW, len(self.keys), *self.keys, self.token, str(LEASE_SECONDS)):
            return False
        self._start()
        return True

    def _start(self) -> None:
        self._thread = threading.Thread(
            target=self._renew, name="summary-worker-lease", daemon=True
        )
        self._thread.start()

    def _renew(self) -> None:
        while not self._stop.wait(RENEW_SECONDS):
            try:
                if self.client.eval(
                    _RENEW, len(self.keys), *self.keys, self.token, str(LEASE_SECONDS)
                ):
                    continue
            except redis.RedisError:
                logger.warning("Summary worker lease renewal failed", exc_info=True)
            self._lost.set()
            return

    def owned(self) -> bool:
        if self._lost.is_set():
            return False
        try:
            return bool(self.client.eval(_OWNED, 1, self.keys[0], self.token))
        except redis.RedisError:
            logger.warning("Summary worker lease ownership could not be verified", exc_info=True)
            return False

    def release(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        try:
            self.client.eval(_RELEASE, len(self.keys), *self.keys, self.token)
        except redis.RedisError:
            logger.warning("Summary worker lease release failed", exc_info=True)

    def publish(self, key: str, value: str, ttl_seconds: int) -> bool:
        """Publish a Redis proof only while this exact lease still owns the key."""
        if self._lost.is_set():
            return False
        return bool(
            self.client.eval(_PUBLISH, 2, self.keys[0], key, self.token, value, str(ttl_seconds))
        )
