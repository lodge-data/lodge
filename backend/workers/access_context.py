"""Explicit worker scopes keep privileged connections out of request handling."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal, NoReturn

import dramatiq
from dramatiq.middleware import SkipMessage

from backend.core.middleware.library_context import clear_library_destination
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    clear_access_principal,
    get_access_principal,
    in_http_request,
    set_request_principal,
)

AccessMode = Literal["system", "principal"]
_worker_pid: int | None = None
_mode: ContextVar[AccessMode | None] = ContextVar("lodge_worker_access_mode", default=None)
_POLICIES: dict[str, dict[str, str]] = json.loads(
    Path(__file__).with_name("access_policies.json").read_text()
)
logger = logging.getLogger(__name__)


def mark_worker_process() -> None:
    """Called by the worker's process-boot hook, never by importing actor modules."""
    global _worker_pid
    _worker_pid = os.getpid()


def system_access_active() -> bool:
    return (
        _worker_pid == os.getpid()
        and _mode.get() == "system"
        and get_access_principal() is None
        and not in_http_request()
    )


def principal_worker_active() -> bool:
    return _worker_pid == os.getpid() and _mode.get() == "principal" and not in_http_request()


def clear_worker_access() -> None:
    _mode.set(None)
    clear_access_principal()
    clear_library_destination()


def require_system_access() -> None:
    if not system_access_active():
        raise RuntimeError("privileged database access requires an explicit system worker scope")


@contextmanager
def scheduler_access_scope() -> Iterator[None]:
    """The scheduler's process entry point owns a system scope for its tick loop."""
    if (
        _worker_pid != os.getpid()
        or _mode.get() is not None
        or get_access_principal() is not None
        or in_http_request()
    ):
        raise RuntimeError("scheduler scope requires an idle, booted worker process")
    token = _mode.set("system")
    try:
        yield
    finally:
        _mode.reset(token)


def reject_access_message(message: Any, reason: str) -> NoReturn:
    # Dramatiq logs and ignores ordinary exceptions raised by middleware.
    # SkipMessage stops execution; failed marks the delivery for dead-lettering.
    message.fail()
    raise SkipMessage(reason)


# A guest or published-app principal reads only the project it opened, and a queued
# job persists no project for it. A job such a principal queued therefore cannot be
# restored as that principal: it is rejected, never run unconfined.
_RESTORABLE_KINDS = ("user", "service_account")


class WorkerAccessMiddleware(dramatiq.Middleware):
    actor_options = {"access_principal"}

    def before_enqueue(self, broker: Any, message: Any, delay: Any) -> None:
        if "access_principal" in message.options:
            return
        principal = get_access_principal()
        if principal is not None:
            message.options["access_principal"] = {
                "kind": principal.kind,
                "id": principal.principal_id,
            }

    def before_process_message(self, broker: Any, message: Any) -> None:
        clear_worker_access()
        policy = _POLICIES.get(message.actor_name)
        if policy is None or policy["mode"] not in ("system", "principal"):
            reject_access_message(
                message, f"worker actor has no reviewed access scope: {message.actor_name}"
            )
        if policy["mode"] == "system":
            _mode.set("system")
            return
        _mode.set("principal")
        raw = message.options.get("access_principal")
        if raw is not None and (
            not isinstance(raw, dict)
            or set(raw) != {"kind", "id"}
            or raw["kind"] not in _RESTORABLE_KINDS
            or not isinstance(raw["id"], str)
            or not raw["id"].strip()
        ):
            reject_access_message(
                message, "worker principal must contain a valid kind and identifier"
            )
        from backend.workers.principal_recovery import recover_job_principal

        try:
            principal = recover_job_principal(message)
        except Exception:
            logger.exception("Cannot restore principal for %s", message.actor_name)
            reject_access_message(message, "cannot restore the persisted job principal")
        if principal is None:
            reject_access_message(message, "job has no active persisted principal")
        if raw is not None and principal != AccessPrincipal(raw["kind"], raw["id"]):
            reject_access_message(
                message, "queued principal does not match the persisted job owner"
            )
        set_request_principal(principal.kind, principal.principal_id)

    def after_process_message(
        self, broker: Any, message: Any, *, result: Any = None, exception: Any = None
    ) -> None:
        clear_worker_access()

    def after_skip_message(self, broker: Any, message: Any) -> None:
        clear_worker_access()
