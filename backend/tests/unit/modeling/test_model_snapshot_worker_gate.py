"""Model input publication runs in a reviewed worker scope, never in a request."""

import os
import uuid
from contextlib import contextmanager

import pytest

from backend.core.middleware.principal_context import (
    AccessPrincipal,
    principal_scope,
    request_principal_scope,
)
from backend.modules.modeling.snapshot_access import _worker
from backend.workers import access_context

OWNER = uuid.uuid4()
AS_OWNER = AccessPrincipal("user", str(OWNER))


@pytest.fixture(autouse=True)
def booted_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())


@contextmanager
def _mode(mode, principal=None):
    token = access_context._mode.set(mode)
    try:
        with principal_scope(principal):
            yield
    finally:
        access_context._mode.reset(token)


def test_a_system_worker_publishes_inputs() -> None:
    with _mode("system"):
        _worker(OWNER)
        _worker()


def test_a_principal_worker_publishes_inputs_for_the_person_who_owns_them() -> None:
    with _mode("principal", AS_OWNER):
        _worker(OWNER)


@pytest.mark.parametrize(
    "principal",
    [
        AccessPrincipal("user", str(uuid.uuid4())),
        AccessPrincipal("service_account", str(OWNER)),
        None,
    ],
)
def test_a_principal_worker_cannot_publish_for_anyone_else(principal) -> None:
    with _mode("principal", principal), pytest.raises(PermissionError):
        _worker(OWNER)


def test_a_principal_worker_cannot_publish_without_a_named_owner() -> None:
    with _mode("principal", AS_OWNER), pytest.raises(PermissionError):
        _worker()


def test_a_request_in_a_principal_worker_never_publishes_inputs() -> None:
    with (
        _mode("principal"),
        request_principal_scope(),
        principal_scope(AS_OWNER),
        pytest.raises(PermissionError),
    ):
        _worker(OWNER)


def test_a_request_in_a_system_worker_never_publishes_inputs() -> None:
    with _mode("system"), request_principal_scope(), pytest.raises(PermissionError):
        _worker()


def test_outside_a_worker_scope_nothing_publishes() -> None:
    with principal_scope(AS_OWNER), pytest.raises(PermissionError):
        _worker(OWNER)
