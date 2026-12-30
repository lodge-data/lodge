"""One turn at a time in a chat, kept true while the turn is busy.

The claim is a Redis key that expires, so a killed process gives the chat back.
It used to be renewed from the event loop that also runs the turn. Whatever held
that loop for longer than the expiry let the claim lapse under a live turn, and
the next wake-up started a second one: two agents then built the same thing in
the same chat.

So the renewal runs on a thread of its own, and the claim names the turn that
holds it. A claim that lapsed anyway is taken back if the chat is still free,
and a turn that finds another one there stops.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import redis

from backend.core.clients.redis import apply_if_token

logger = logging.getLogger(__name__)


class RunOwnership:
    """Holds one chat's claim until released, or until another turn has it."""

    def __init__(
        self,
        client: redis.Redis,
        *,
        key: str,
        token: str,
        companions: list[str],
        ttl_seconds: int,
        interval_seconds: float,
        on_lost: Callable[[], None],
    ) -> None:
        self._client = client
        self._key = key
        self._token = token
        self._companions = companions
        self._ttl_seconds = ttl_seconds
        self._interval_seconds = interval_seconds
        self._on_lost = on_lost
        self._stop = threading.Event()
        self.lost = False
        self._thread = threading.Thread(
            target=self._renew_until_stopped, daemon=True, name="run-ownership"
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """End renewal. The claim itself stays until released or expired."""
        self._stop.set()

    def release(self) -> bool:
        """Give the chat back, unless another turn already has it."""
        return apply_if_token(self._client, self._key, self._token)

    def _renew_until_stopped(self) -> None:
        while not self._stop.is_set():
            try:
                kept = self._renew()
            except Exception:  # noqa: BLE001 - Redis may be back at the next beat
                logger.exception("Could not renew the claim on %s", self._key)
                kept = True
            if not kept:
                self.lost = True
                logger.error("Another turn holds %s; this one stops", self._key)
                self._on_lost()
                return
            self._stop.wait(self._interval_seconds)

    def _renew(self) -> bool:
        renewed = apply_if_token(
            self._client, self._key, self._token, expire_seconds=self._ttl_seconds
        )
        if not renewed and not self._stop.is_set():
            if not self._client.set(self._key, self._token, nx=True, ex=self._ttl_seconds):
                # Compared again: a renewal can fail because the key changed
                # while it was read, not because another turn took it.
                return self._client.get(self._key) == self._token.encode()
            logger.warning("Took back the lapsed claim on %s", self._key)
        for companion in self._companions:
            self._client.expire(companion, self._ttl_seconds)
        return True


__all__ = ["RunOwnership"]
