"""The real runtime router confines owner metadata connections to reviewed system work."""

import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.core.db.role_validation import ROLE_STATE_SQL, validate_role_state
from backend.core.middleware.principal_context import principal_scope, request_principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.workers import access_context, runtime, system_database
from backend.workers.model_deployment_scope import deployment_tenant_id

pytestmark = pytest.mark.integration


def test_real_router_uses_nonowner_request_and_guarded_owner_scheduler_connections(
    engine, database_url, runtime_database_url, monkeypatch
):
    monkeypatch.setattr(
        runtime,
        "settings",
        SimpleNamespace(
            database_url=runtime_database_url,
            debug=False,
            worker_database_pool_size=1,
            worker_database_max_overflow=0,
        ),
    )
    monkeypatch.setattr(runtime, "_engine", None)
    monkeypatch.setattr(system_database, "_engine", None)
    monkeypatch.setattr(system_database, "_engine_pid", None)
    monkeypatch.setattr(system_database, "owner_database_url", lambda: database_url)
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    normal = privileged = None
    try:
        with request_principal_scope():
            normal = runtime.get_engine()
            with normal.connect() as connection:
                state = tuple(connection.execute(text(ROLE_STATE_SQL)).one())
                validate_role_state(state, system=False)
                assert not any(state[:3])
        with (
            principal_scope(None),
            access_context.scheduler_access_scope(),
            tenant_scope(uuid.uuid4()),
        ):
            privileged = runtime.get_engine()
            assert privileged is not normal
            with privileged.connect() as connection:
                state = tuple(connection.execute(text(ROLE_STATE_SQL)).one())
                validate_role_state(state, system=True)
                assert any(state[:3])
            with pytest.raises(ValueError, match="tenant"):
                deployment_tenant_id(uuid.uuid4())
        with pytest.raises(RuntimeError, match="explicit system worker scope"):
            with privileged.connect():
                pytest.fail("retained owner pool escaped scheduler scope")
    finally:
        for pool in (normal, privileged):
            if pool is not None:
                pool.dispose()
