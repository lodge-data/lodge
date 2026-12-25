"""The read-cache worker cannot use its system pool while acting as a guest."""

import uuid

import pytest
from sqlalchemy import text

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology import read_model_entities
from backend.modules.ontology.read_cache import recorder, store
from backend.modules.ontology.read_cache.recorder import SystemReadRecorder
from backend.tests.support.test_database import RUNTIME_ROLE
from backend.workers import access_context, runtime, system_database
from backend.workers import read_cache_refresh as actor

pytestmark = pytest.mark.integration


def test_worker_uses_a_governed_pool_for_refresh_and_its_required_audit(
    engine, owner_engine, monkeypatch
) -> None:
    project_id = uuid.uuid4()
    seen_roles = []

    def project_tenant(session, _project_id):
        session.execute(text("SELECT 1"))  # Force a system-pool checkout before changing scope.
        return None

    def refresh(session, project, _specs):
        seen_roles.append(session.execute(text("SELECT current_user")).scalar_one())
        SystemReadRecorder(project)(session, surface="test.page", details={})
        return {"refreshed": 1}

    from backend.api.ontology import read_cache_refresh

    monkeypatch.setattr(access_context, "_worker_pid", None)
    monkeypatch.setattr(runtime, "_engine", None)
    monkeypatch.setattr(system_database, "_engine", None)
    monkeypatch.setattr(read_model_entities, "project_tenant_id", project_tenant)
    monkeypatch.setattr(read_cache_refresh, "refresh_project", refresh)
    monkeypatch.setattr(store, "release_lease", lambda *_: None)
    monkeypatch.setattr(recorder, "REFRESH_EVENT", "test.read_cache.refresh.scope")
    access_context.mark_worker_process()
    try:
        with principal_scope(None), tenant_scope(None), access_context.scheduler_access_scope():
            actor.refresh_read_cache_project.fn(str(project_id), None, [])
        assert seen_roles == [RUNTIME_ROLE]
        with owner_engine.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM audit_log "
                        "WHERE event_type=:event AND target_id=:target"
                    ),
                    {"event": "test.read_cache.refresh.scope", "target": str(project_id)},
                )
                == 1
            )
    finally:
        if runtime._engine is not None:
            runtime._engine.dispose()
        if system_database._engine is not None:
            system_database._engine.dispose()
