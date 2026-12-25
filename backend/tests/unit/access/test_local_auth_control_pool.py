"""Authentication's user lookup runs off the event loop, on the control pool.

It used to check out a request-pool connection synchronously on the event
loop. With the pool exhausted, that one call froze the whole API process for
the pool timeout, so requests that needed no database stalled too, and
handlers holding connections could not resume to release them.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import contextmanager

from backend.core.auth import tokens
from backend.core.auth.base import AuthUser
from backend.core.auth.local import LocalAuthProvider


class _NoUsers:
    def get(self, model, key):
        return None


async def test_a_slow_user_lookup_does_not_stall_the_event_loop(monkeypatch):
    user_id = uuid.uuid4()

    async def token_user(token: str) -> AuthUser:
        return AuthUser(user_id=str(user_id), email="a@example.com", display_name="a")

    @contextmanager
    def slow_control_session():
        time.sleep(0.5)  # a starved pool: the checkout blocks its thread
        yield _NoUsers()

    def request_pool_unavailable():
        raise AssertionError("authentication must not use the request pool")

    monkeypatch.setattr(tokens, "validate_access_token", token_user)

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    running = asyncio.create_task(ticker())
    try:
        provider = LocalAuthProvider(
            request_pool_unavailable, control_session_factory=slow_control_session
        )
        user = await provider.validate_access_token("t")
    finally:
        running.cancel()

    assert user is None  # no such user in the stub session
    assert ticks >= 10, "the event loop was blocked during the user lookup"
