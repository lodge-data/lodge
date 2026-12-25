from __future__ import annotations

from collections.abc import Callable

from sqlmodel import Session

import backend.core.db.access_settings  # noqa: F401 -- installs identity stamping
import backend.core.db.input_writes  # noqa: F401 -- exact write proofs

_session_factory: Callable[[], Session] | None = None
_control_session_factory: Callable[[], Session] | None = None


def set_session_factory(factory: Callable[[], Session]) -> None:
    global _session_factory
    _session_factory = factory


def set_control_session_factory(factory: Callable[[], Session]) -> None:
    global _control_session_factory
    _control_session_factory = factory


def get_session() -> Session:
    if _session_factory is None:
        raise RuntimeError("Session factory not configured")
    return _session_factory()


def get_control_session() -> Session:
    """A session for short control transactions: authentication, admission, metering.

    These run inside requests and jobs that already hold a session, so taking
    them from the same pool is a nested checkout. Once every pooled connection
    belongs to a caller waiting on its own nested checkout, nothing returns a
    connection until the pool timeout, and every request fails meanwhile,
    authentication included. Every process
    therefore registers a separate control pool, and an unregistered one fails
    here rather than silently sharing its main pool.
    """
    if _control_session_factory is None:
        raise RuntimeError("Control session factory not configured")
    return _control_session_factory()
