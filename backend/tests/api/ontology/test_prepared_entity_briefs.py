"""Completed cards retain live authorization and atomically published context."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.network import entity_brief as api
from backend.api.ontology.entity_read_recorder import REFRESH_EVENT
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_brief_snapshots import EntityBriefSnapshot
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.prepared import BriefRequest, read_prepared_brief
from backend.modules.ontology.insights.refresh import Freshness, PreparedType, refresh_batch
from backend.tests.api.network.test_public_app_network_reads import _token
from backend.tests.integration.access.test_operation_runs_access import _protect_property
from backend.tests.integration.ontology.test_relationship_window_walk_fallback import _edge, _entity
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_operation
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]
REQUEST = BriefRequest(None, 7, ())


@pytest.fixture(autouse=True)
def _request_only_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    # These clients share the fixture's savepoint Session. Production maintenance
    # uses an independent connection; running it here races the request's flush.
    from backend.modules.metering.request_admission import admission

    monkeypatch.setattr(admission, "_ensure_maintenance", lambda: None)


def _withhold_public(session, project, entity, *, property_name=None):
    keys = define_dimension(session, project, f"brief-public-{uuid.uuid4().hex[:8]}", ["staff"])
    restrict_operation(
        session, keys, "entity", entity.id, "embed", "staff", property_name=property_name
    )
    session.commit()


def _rebuild_all() -> Freshness:
    """A pass that finds every existing card stale and past the rebuild floor."""
    return Freshness("no-card-was-built-from-this", datetime.now(timezone.utc) + timedelta(hours=2))


def _prepare(session: Session, project: Project) -> list[EntityBriefSnapshot]:
    session.commit()
    commit_boundary(session)
    count = refresh_batch(
        session,
        project=project,
        configured=PreparedType("person", REQUEST),
        freshness=_rebuild_all(),
        check_cancelled=lambda: None,
    )
    assert count
    return list(session.exec(select(EntityBriefSnapshot)).all())


def _get(client: TestClient, project: Project, entity: Entity, **params):
    return client.get(
        f"/api/network/entity/{entity.id}/brief", params={"project_id": str(project.id), **params}
    )


def _forbid_compute(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args, **kwargs):
        raise AssertionError("a prepared card recomputed its context")

    monkeypatch.setattr(api, "compute_entity_brief", forbidden)


def test_first_private_and_public_reads_use_completed_refresh(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = _entity(db_session, project, "person", "Prepared person")
    token = _token(publisher, project)
    snapshots = _prepare(db_session, project)
    _forbid_compute(monkeypatch)
    for path, params in [
        (f"/api/network/entity/{entity.id}/brief", {"project_id": str(project.id)}),
        (f"/api/public-apps/{token}/network/entity/{entity.id}/brief", {}),
    ]:
        client = visitor if not params else publisher
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body.pop("completed_refresh") is True
        assert body == snapshots[0].payload


def test_ordinary_data_updates_do_not_force_context_recalculation(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = _entity(db_session, project, "person", "Before refresh")
    snapshot = _prepare(db_session, project)[0]
    entity.canonical_name = "After refresh"
    db_session.add(entity)
    db_session.commit()
    commit_boundary(db_session)
    _forbid_compute(monkeypatch)
    response = _get(admin_client, project, entity)
    assert response.status_code == 200, response.text
    assert response.json()["as_of"] == snapshot.payload["as_of"]
    assert response.json()["canonical_name"] == "Before refresh"


@pytest.mark.parametrize(
    "rule", ["object", "property", "relationship", "record", "missing_triggers"]
)
def test_every_current_policy_mechanism_refuses_prepared_context(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    rule: str,
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    neighbor = _entity(db_session, project, "person", "Neighbor")
    _edge(db_session, project, entity, neighbor)
    _prepare(db_session, project)
    if rule == "record":
        keys = define_dimension(db_session, project, "brief_record", ["staff"])
        restrict_entity(db_session, keys, neighbor.id, "staff")
    elif rule == "missing_triggers":
        from backend.modules.ontology.read_cache import fence

        monkeypatch.setattr(fence, "triggers_installed", lambda *a, **k: False)
    elif rule == "relationship":
        edge = db_session.exec(select(EntityRelationship)).one()
        keys = define_dimension(db_session, project, "brief_edge", ["staff"])
        from backend.tests.support.guest_access import restrict_record

        restrict_record(db_session, keys, "entity_relationships", edge.id, "staff")
    else:
        keys = define_dimension(db_session, project, "brief_property", ["staff"])
        if rule == "object":
            restrict_entity(db_session, keys, neighbor.id, "staff")
        else:
            neighbor.properties = {"secret": "restricted"}
            db_session.add(neighbor)
            db_session.flush()
            _protect_property(db_session, keys, neighbor, "secret", "staff")
    db_session.commit()
    commit_boundary(db_session)
    response = _get(admin_client, project, entity)
    assert response.status_code == 200, response.text
    assert "completed_refresh" not in response.json()


def test_required_audit_commits_with_each_complete_batch(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    snapshot = _prepare(db_session, project)[0]
    events = db_session.exec(select(AuditLog).where(AuditLog.event_type == REFRESH_EVENT)).all()
    assert len(events) == 1
    assert events[0].details["entity_ids"] == [str(entity.id)]
    assert events[0].details["as_of"] == snapshot.payload["as_of"]


def test_failed_required_audit_cannot_replace_previous_refresh(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.ops import audit_chain
    from backend.core.ops.audit_log import AuditLogWriteError

    entity = _entity(db_session, project, "person", "Before")
    old_payload = _prepare(db_session, project)[0].payload
    entity.canonical_name = "After"
    db_session.add(entity)
    db_session.commit()
    commit_boundary(db_session)

    def fail(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(audit_chain, "advance_chain_watermark", fail)
    with pytest.raises(AuditLogWriteError):
        refresh_batch(
            db_session,
            project=project,
            configured=PreparedType("person", REQUEST),
            freshness=_rebuild_all(),
            check_cancelled=lambda: None,
        )
    assert db_session.exec(select(EntityBriefSnapshot)).one().payload == old_payload


@pytest.mark.parametrize("property_name", [None, "secret"])
def test_new_neighbor_marking_invalidates_shared_context_on_public_read(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    property_name: str | None,
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    neighbor = _entity(db_session, project, "person", "Neighbor")
    token = _token(publisher, project)
    _prepare(db_session, project)
    _withhold_public(db_session, project, neighbor, property_name=property_name)
    commit_boundary(db_session)
    response = visitor.get(f"/api/public-apps/{token}/network/entity/{entity.id}/brief")
    assert response.status_code == 200, response.text
    assert "completed_refresh" not in response.json()


def test_cached_card_never_bypasses_subject_marking_or_project_scope(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    token = _token(publisher, project)
    _prepare(db_session, project)
    _withhold_public(db_session, project, entity)
    commit_boundary(db_session)
    response = visitor.get(f"/api/public-apps/{token}/network/entity/{entity.id}/brief")
    assert response.status_code == 404, response.text
    response = _get(publisher, project, entity, project_id=str(uuid.uuid4()))
    assert response.status_code in {403, 404}


@pytest.mark.parametrize("dimension", ["branch", "tenant", "project", "parameters"])
def test_snapshot_identity_cannot_cross_scope(
    db_session: Session,
    project: Project,
    dimension: str,
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    _prepare(db_session, project)
    db_session.refresh(project)
    request = REQUEST
    if dimension == "branch":
        with selected_branch_scope(uuid.uuid4()):
            assert (
                read_prepared_brief(db_session, entity=entity, project=project, request=request)
                is None
            )
        return
    if dimension == "tenant":
        project = project.model_copy(update={"tenant_id": uuid.uuid4()})
    elif dimension == "project":
        project = project.model_copy(update={"id": uuid.uuid4()})
    else:
        request = BriefRequest(None, 8, ())
    assert read_prepared_brief(db_session, entity=entity, project=project, request=request) is None


@pytest.mark.parametrize("checks_before_cancel", [1, 2, 3])
def test_failed_or_cancelled_batch_keeps_previous_complete_snapshots(
    db_session: Session,
    project: Project,
    checks_before_cancel: int,
) -> None:
    for name in ("First", "Second"):
        _entity(db_session, project, "person", name)
    snapshots = _prepare(db_session, project)
    before = {row.id: row.payload for row in snapshots}
    checked = 0

    def cancel():
        nonlocal checked
        checked += 1
        if checked > checks_before_cancel:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        with db_session.begin_nested():
            refresh_batch(
                db_session,
                project=project,
                configured=PreparedType("person", REQUEST),
                freshness=_rebuild_all(),
                check_cancelled=cancel,
            )
    after = {row.id: row.payload for row in db_session.exec(select(EntityBriefSnapshot)).all()}
    assert after == before


@pytest.mark.parametrize(
    "previous_format", ["entity-brief-completed-v1", "entity-brief-completed-v2"]
)
def test_previous_card_format_cannot_reuse_an_older_signal_window(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, previous_format: str
) -> None:
    from backend.modules.ontology.insights import prepared

    entity = _entity(db_session, project, "person", "Before signal ordering changed")
    snapshot = _prepare(db_session, project)[0]
    with monkeypatch.context() as previous:
        previous.setattr(prepared, "FORMAT", previous_format)
        snapshot.request_key = REQUEST.identity(entity.id, project)
    db_session.add(snapshot)
    db_session.commit()
    commit_boundary(db_session)
    assert read_prepared_brief(db_session, entity=entity, project=project, request=REQUEST) is None


def test_completed_card_reads_score_history_written_after_it_was_built(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hourly scorer writes history outside the data version, so a card that
    is not rebuilt for it still shows the latest trend."""
    from backend.modules.ontology.insights.service import BRIEF_SCORE_PROPERTY
    from backend.modules.ontology.timeseries.observations import (
        insert_entity_timeseries_observation,
    )

    entity = _entity(db_session, project, "person", "Scored person")
    snapshot = _prepare(db_session, project)[0]
    assert snapshot.payload["trend"]["points"] == []
    now = datetime.now(timezone.utc)
    for hours, value in ((30, 40.0), (1, 55.0)):
        insert_entity_timeseries_observation(
            db_session,
            entity=entity,
            property_name=BRIEF_SCORE_PROPERTY,
            observed_at=now - timedelta(hours=hours),
            value=value,
            value_type="number",
            evidence="scheduled scorer",
            actor_id=None,
        )
    db_session.commit()
    commit_boundary(db_session)
    _forbid_compute(monkeypatch)
    response = _get(admin_client, project, entity)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["completed_refresh"] is True
    assert body["as_of"] == snapshot.payload["as_of"]
    assert [point["value"] for point in body["trend"]["points"]] == [40.0, 55.0]
    assert body["trend"]["delta"] == 15.0
