"""Lifecycle owner pools preserve the worker boundary, including cached connections."""

import os

import pytest

from backend.core.middleware.principal_context import (
    AccessPrincipal,
    principal_scope,
    request_principal_scope,
)
from backend.core.runtime.sessions import lifecycle_pool_limits
from backend.workers import access_context, lifecycle_database


@pytest.mark.parametrize("kind", ["heartbeat", "progress"])
def test_only_current_system_workers_obtain_owner_lifecycle_pools(monkeypatch, kind):
    created = []
    owner = object()
    monkeypatch.setattr(lifecycle_database, "_engines", {})
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(
        lifecycle_database,
        "create_system_engine",
        lambda **kwargs: created.append(kwargs) or owner,
    )
    with principal_scope(None):
        with pytest.raises(RuntimeError, match="explicit system worker scope"):
            lifecycle_database.lifecycle_engine(kind)
        with access_context.scheduler_access_scope():
            assert lifecycle_database.lifecycle_engine(kind) is owner
            assert lifecycle_database.lifecycle_engine(kind) is owner
            assert len(created) == 1
            with request_principal_scope(), pytest.raises(RuntimeError):
                lifecycle_database.lifecycle_engine(kind)
            with principal_scope(AccessPrincipal("user", "person")), pytest.raises(RuntimeError):
                lifecycle_database.lifecycle_engine(kind)
        with pytest.raises(RuntimeError):
            lifecycle_database.lifecycle_engine(kind)
    assert len(created) == 1


@pytest.mark.parametrize("capacity", [2, 3, 4, 5, 8])
def test_runtime_and_owner_lifecycle_pools_share_the_declared_budget(capacity):
    runtime = lifecycle_pool_limits(1, capacity - 1, system=False)
    system = lifecycle_pool_limits(1, capacity - 1, system=True)
    assert sum(runtime) + sum(system) == capacity
    assert sum(runtime) >= 1 and sum(system) >= 1
