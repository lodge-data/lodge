"""The process's PostHog client, and the capture calls built on it.

Off unless ``settings.posthog_active``: every function here is then a cheap
no-op, which is the state of every test unless it installs a client with
:func:`install_client`. Events are queued and sent in batches by the posthog
library's consumer thread, so a capture never waits on the network.

Every event passes :func:`backend.modules.analytics.properties.scrub_message`
before it is queued. An event that fails the allowlist is dropped and logged;
analytics never raises into the product path that emitted it.
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session as OrmSession

from backend.config import settings
from backend.modules.analytics.properties import (
    AnalyticsPropertyError,
    clean_distinct_id,
    clean_properties,
    scrub_message,
)

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_client: Any = None
_client_pid: int | None = None
_installed: Any = None
_PENDING_KEY = "lodge_analytics_pending"
#: Distinct id for personless events with neither a user nor a tenant.
SYSTEM_DISTINCT_ID = str(uuid.UUID(int=0))

Sink = Callable[[dict[str, Any]], None]


def build_client(*, api_key: str, host: str, send: bool = True, sink: Sink | None = None) -> Any:
    """A posthog client with the allowlist installed.

    ``sink`` sees each scrubbed message; tests use it with ``send=False``.
    """

    from posthog import Posthog

    def before_send(message: dict[str, Any]) -> dict[str, Any] | None:
        try:
            scrubbed = scrub_message(message)
        except AnalyticsPropertyError:
            logger.error(
                "Dropped analytics event %r: not allowlisted", message.get("event"), exc_info=True
            )
            return None
        if sink is not None:
            sink(scrubbed)
        return scrubbed

    return Posthog(
        api_key,
        host=host,
        send=send,
        sync_mode=not send,
        before_send=before_send,
        disable_geoip=True,
        enable_exception_autocapture=False,
        capture_exception_code_variables=False,
        super_properties={"environment": settings.posthog_environment},
    )


def install_client(client: Any) -> None:
    """Use ``client`` in this process (tests); ``None`` restores settings."""

    global _installed
    _installed = client


def get_client() -> Any:
    """This process's client, or ``None`` when analytics is off.

    Created lazily and per process id: a worker that forks after import must
    not reuse the parent's consumer thread, which does not exist in the child.
    """

    global _client, _client_pid
    if _installed is not None:
        return _installed
    if not settings.posthog_active:
        return None
    pid = os.getpid()
    if _client is not None and _client_pid == pid:
        return _client
    with _lock:
        if _client is None or _client_pid != pid:
            _client = build_client(api_key=settings.posthog_api_key, host=settings.posthog_host)
            _client_pid = pid
    return _client


def is_active() -> bool:
    return get_client() is not None


def tenant_distinct_id(tenant_id: uuid.UUID) -> str:
    """The distinct id for server events no person caused (billing, jobs)."""

    return f"tenant_{tenant_id}"


def _identity(
    tenant_id: uuid.UUID | None, user_id: uuid.UUID | None
) -> tuple[str, dict[str, str] | None]:
    """The distinct id and groups for an event caused by ``user_id`` in ``tenant_id``."""

    if user_id is not None:
        distinct_id = clean_distinct_id(user_id)
    else:
        distinct_id = tenant_distinct_id(tenant_id) if tenant_id else SYSTEM_DISTINCT_ID
    groups = {"tenant": str(tenant_id)} if tenant_id is not None else None
    return distinct_id, groups


def capture(
    event: str,
    *,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None = None,
    visitor_id: str | None = None,
    properties: Mapping[str, Any] | None = None,
) -> None:
    """Send one allowlisted event, grouped under its tenant.

    With a ``user_id`` the event belongs to that person, and with a
    ``visitor_id`` (a landing browser's anonymous id) to that visitor. Without
    either it is a personless tenant event, so PostHog creates no person
    profile for it.
    """

    client = get_client()
    if client is None:
        return
    try:
        props = clean_properties({**(properties or {}), "tenant_id": tenant_id})
        distinct_id, groups = _identity(tenant_id, user_id)
        if visitor_id is not None:
            distinct_id = clean_distinct_id(visitor_id)
        elif user_id is None:
            props["$process_person_profile"] = False
        client.capture(event, distinct_id=distinct_id, properties=props, groups=groups)
    except AnalyticsPropertyError:
        logger.error("Dropped analytics event %r: not allowlisted", event, exc_info=True)
    except Exception:  # noqa: BLE001 -- analytics never breaks the product path
        logger.warning("Analytics capture failed for %r", event, exc_info=True)


def capture_exception(
    exc: BaseException,
    *,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None = None,
    properties: Mapping[str, Any] | None = None,
) -> None:
    """Send ``exc`` to PostHog error tracking (type and frames, no message)."""

    client = get_client()
    if client is None:
        return
    try:
        props = clean_properties({**(properties or {}), "tenant_id": tenant_id})
        props["$process_person_profile"] = user_id is not None
        distinct_id, groups = _identity(tenant_id, user_id)
        client.capture_exception(exc, distinct_id=distinct_id, properties=props, groups=groups)
    except Exception:  # noqa: BLE001
        logger.warning("Analytics exception capture failed", exc_info=True)


def alias(*, anonymous_id: str, user_id: uuid.UUID) -> None:
    """Join a pre-signup browser session to the user it became."""

    client = get_client()
    if client is None:
        return
    try:
        client.alias(clean_distinct_id(anonymous_id), clean_distinct_id(user_id))
    except Exception:  # noqa: BLE001
        logger.warning("Analytics alias failed", exc_info=True)


def group_identify(tenant_id: uuid.UUID, properties: Mapping[str, Any]) -> None:
    client = get_client()
    if client is None:
        return
    try:
        client.group_identify(
            "tenant",
            str(tenant_id),
            clean_properties(properties),
            distinct_id=tenant_distinct_id(tenant_id),
        )
    except Exception:  # noqa: BLE001
        logger.warning("Analytics group identify failed", exc_info=True)


def after_commit(session: OrmSession, emit: Callable[[], None]) -> None:
    """Run ``emit`` once ``session``'s outermost transaction commits.

    An analytics event for a signup, invoice or provisioning that rolled back
    would count something that never happened. The event belongs to the
    innermost transaction open now: rolling back that SAVEPOINT, or any
    transaction around it, drops it; releasing a SAVEPOINT does not send it.
    """

    if get_client() is None:
        return
    owner = session.get_nested_transaction() or session.get_transaction()
    pending: list[tuple[Any, Callable[[], None]]] = session.info.setdefault(_PENDING_KEY, [])
    pending.append((owner, emit))


def _within(transaction: Any, ancestor: Any) -> bool:
    while transaction is not None:
        if transaction is ancestor:
            return True
        transaction = transaction.parent
    return False


@sa_event.listens_for(OrmSession, "after_commit")
def _run_pending(session: OrmSession) -> None:
    # SQLAlchemy also fires after_commit when a SAVEPOINT is released; only the
    # outermost commit makes the work durable.
    if session.in_nested_transaction():
        return
    pending = session.info.pop(_PENDING_KEY, None)
    for _, emit in pending or ():
        try:
            emit()
        except Exception:  # noqa: BLE001
            logger.warning("Deferred analytics capture failed", exc_info=True)


@sa_event.listens_for(OrmSession, "after_soft_rollback")
def _drop_pending(session: OrmSession, previous_transaction: Any) -> None:
    pending = session.info.get(_PENDING_KEY)
    if not pending:
        return
    session.info[_PENDING_KEY] = [
        item for item in pending if not _within(item[0], previous_transaction)
    ]


def flush() -> None:
    client = _installed or _client
    if client is not None and _client_pid in (None, os.getpid()):
        try:
            client.flush()
        except Exception:  # noqa: BLE001
            logger.warning("Analytics flush failed", exc_info=True)


def shutdown() -> None:
    global _client, _client_pid
    with _lock:
        client, _client, _client_pid = _client, None, None
    if client is not None:
        try:
            client.shutdown()
        except Exception:  # noqa: BLE001
            logger.warning("Analytics shutdown failed", exc_info=True)
