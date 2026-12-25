"""Empty briefs retain canonical identity without planning every edge policy."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from backend.tests.integration.ontology.test_relationship_window_walk_fallback import _edge, _entity, _merge

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _forbid_full_window(monkeypatch: pytest.MonkeyPatch) -> None:
    original = Session.execute

    def execute(self, statement, *args, **kwargs):
        sql = str(statement)
        if "ranked.position > :relationship_offset" in sql and "candidate_relationships AS" in sql:
            raise AssertionError("an empty brief planned the complete relationship query")
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", execute)


def test_empty_brief_skips_full_relationship_query_at_route(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity = _entity(db_session, project, "person", "Unconnected object")
    db_session.commit()
    _forbid_full_window(monkeypatch)
    response = admin_client.get(
        f"/api/network/entity/{entity.id}/brief", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(entity.id)
    assert body["relationships"] == []
    assert body["relationships_total"] == 0
    assert body["activity"]["active"] == []


@pytest.mark.parametrize("certified", [False, True])
@pytest.mark.parametrize("connected", [False, True])
def test_empty_proof_resolves_members_and_never_hides_their_edges(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    certified: bool,
    connected: bool,
) -> None:
    canonical = _entity(db_session, project, "country", "Canonical")
    alias = _entity(db_session, project, "country", "Alias")
    target = _entity(db_session, project, "country", "Target")
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    _merge(db_session, project, revision, alias, canonical)
    if connected:
        _edge(db_session, project, alias, target)
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    if certified:
        db_session.flush()
        persist_effective_memberships(db_session, revision=revision)
    db_session.commit()
    if not connected:
        _forbid_full_window(monkeypatch)
    windows = canonical_relationship_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[canonical.id, alias.id],
        limit_per_entity=6,
        group_by_relationship_type=True,
    )
    assert set(windows) == {canonical.id, alias.id}
    for window in windows.values():
        assert window.canonical_entity_id == canonical.id
        assert window.total == int(connected)
        assert len(window.rows) == int(connected)
        assert window.type_totals == ({"mentions": 1} if connected else {})


def test_mixed_batch_keeps_empty_and_connected_windows(
    db_session: Session, project: Project
) -> None:
    source = _entity(db_session, project, "country", "Connected")
    target = _entity(db_session, project, "country", "Endpoint")
    empty = _entity(db_session, project, "country", "Empty")
    _edge(db_session, project, source, target)
    db_session.commit()
    windows = canonical_relationship_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[source.id, empty.id],
        limit_per_entity=6,
    )
    assert set(windows) == {source.id, empty.id}
    assert windows[source.id].total == 1
    assert len(windows[source.id].rows) == 1
    assert windows[empty.id].canonical_entity_id == empty.id
    assert windows[empty.id].total == 0
    assert windows[empty.id].rows == []
