"""Background preparation visits unseen objects and preserves bounded jobs."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event
from sqlmodel import Session, select

from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.knowledge.entity_brief_snapshots import EntityBriefSnapshot
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.entity_brief_refresh import enqueue_due_brief_refreshes
from backend.modules.ontology.entity_types.service import create_type_definition
from backend.modules.ontology.insights.prepared import BriefRequest
from backend.modules.ontology.insights.refresh import configured_types, refresh_project
from backend.modules.ontology.insights.scoring import briefed_types
from backend.tests.integration.ontology.test_relationship_window_walk_fallback import _entity
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_refresh_bounds_candidate_columns_before_complete_hydration(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    from backend.modules.ontology.insights import refresh

    text_value = "Complete field: éclair, İstanbul, 東京. " * 300
    entities = [_entity(db_session, project, "person", f"Person {index}") for index in range(55)]
    for entity in entities:
        entity.properties = {"complete_text": text_value}
        db_session.add(entity)
    _declare(db_session, project, {})
    configured = configured_types(db_session, project)[0]
    captured, hydrated = [], []
    compute = refresh.compute_entity_brief

    def compute_complete(session, **kwargs):
        entity = kwargs["entity"]
        assert entity.properties["complete_text"] == text_value
        hydrated.append(entity.id)
        return compute(session, **kwargs)

    def capture(_connection, _cursor, statement, _params, _context, _many):
        if "pending_briefs" in statement:
            captured.append(statement)

    monkeypatch.setattr(refresh, "compute_entity_brief", compute_complete)
    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        count = refresh.refresh_batch(
            db_session,
            project=project,
            configured=configured,
            freshness=refresh.Freshness("unbuilt", datetime.now(timezone.utc)),
            check_cancelled=lambda: None,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)

    assert count == 50
    assert len(set(hydrated)) == 50
    assert set(hydrated) <= {entity.id for entity in entities}
    assert len(db_session.exec(select(EntityBriefSnapshot)).all()) == 50
    assert captured, "The actual refresh must select a bounded narrow candidate batch"
    columns = re.search(r"AS MATERIALIZED\s*\(SELECT (.*?)\sFROM entities", captured[0], re.S)
    assert columns is not None, captured[0]
    assert "entities.properties" not in columns.group(1)
    assert "entity_brief_snapshots.payload" not in columns.group(1)


def _declare(session: Session, project: Project, config: dict):
    definition = create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
    )
    definition.summary_card = {"brief": config}
    session.add(definition)
    session.commit()
    commit_boundary(session)
    return definition


def _run(session: Session, project: Project, **kwargs):
    calls = []
    result = refresh_project(
        project.id,
        session_factory=lambda: nullcontext(session),
        check_cancelled=lambda: None,
        report=lambda stage, **values: calls.append((stage, values)),
        **kwargs,
    )
    return result, calls


def test_background_pass_prepares_every_unvisited_entity_including_unscored(
    db_session: Session,
    project: Project,
) -> None:
    for index in range(13):
        _entity(db_session, project, "person", f"Person {index}")
    _declare(db_session, project, {})
    result, calls = _run(db_session, project)
    assert result == {"prepared": 13, "total": 13, "complete": True}
    snapshots = db_session.exec(select(EntityBriefSnapshot)).all()
    assert len(snapshots) == 13
    assert all(row.payload["score"] is None for row in snapshots)
    assert all("nearby" in row.payload and "trend" in row.payload for row in snapshots)
    assert calls[-1] == ("cards_ready", {"items": 13, "total": 13, "force": True})
    result, _ = _run(db_session, project)
    assert result == {"prepared": 0, "total": 0, "complete": True}


def test_changed_declaration_atomically_replaces_one_snapshot_per_entity(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, "person", "Person")
    definition = _declare(db_session, project, {})
    _run(db_session, project)
    old = db_session.exec(select(EntityBriefSnapshot)).one()
    old_id, old_key = old.id, old.request_key
    definition.summary_card = {"brief": {"signal_days": 14, "glance_properties": ["score"]}}
    db_session.add(definition)
    db_session.commit()
    commit_boundary(db_session)
    _run(db_session, project)
    current = db_session.exec(select(EntityBriefSnapshot)).one()
    assert current.id == old_id
    assert current.request_key != old_key
    assert current.request_key == BriefRequest(None, 14, ("score",)).identity(entity.id, project)
    assert current.payload["signal_days"] == 14


def test_time_budget_leaves_a_visible_pending_pass_without_partial_cards(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.insights import refresh

    _entity(db_session, project, "person", "Person")
    _declare(db_session, project, {})
    monkeypatch.setattr(refresh, "PASS_SECONDS", 0)
    result, calls = _run(db_session, project)
    assert result == {"prepared": 0, "total": 1, "complete": False}
    assert calls[-1][0] == "cards_pending"
    assert not db_session.exec(select(EntityBriefSnapshot)).all()


@pytest.mark.parametrize(
    "status,stage,minutes,expected",
    [
        ("queued", None, 120, 0),
        ("running", None, 120, 0),
        ("cancelled", "cards_pending", 5, 0),
        ("succeeded", "cards_pending", 5, 1),
        ("succeeded", "cards_ready", 5, 0),
        ("succeeded", "cards_ready", 11, 1),
    ],
)
def test_scheduler_continues_pending_passes_without_duplicating_or_undoing_cancel(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    stage: str | None,
    minutes: int,
    expected: int,
) -> None:
    from backend.modules.asset_graph.dispatch import single

    monkeypatch.setattr(
        single, "schedule_asset_graph_drain_after_commit", lambda session, **_: None
    )
    _declare(db_session, project, {})
    assert enqueue_due_brief_refreshes(db_session) == 1
    db_session.flush()
    job = db_session.exec(select(AssetGraphExecution)).one()
    job.status, job.stage = status, stage
    job.last_finished_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    db_session.add(job)
    db_session.flush()
    assert enqueue_due_brief_refreshes(db_session) == expected


def test_declared_parameters_match_the_card_request(db_session: Session, project: Project) -> None:
    _declare(
        db_session,
        project,
        {
            "signal_days": 14,
            "score_property": "score",
            "glance_properties": [" change ", "score", "change"],
        },
    )
    assert configured_types(db_session, project)[0].request == BriefRequest(
        "score", 14, ("change", "score")
    )


def test_cancelling_a_queued_pass_is_not_undone_by_the_next_tick(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.asset_graph.dispatch import single

    monkeypatch.setattr(
        single, "schedule_asset_graph_drain_after_commit", lambda session, **_: None
    )
    _declare(db_session, project, {})
    assert enqueue_due_brief_refreshes(db_session) == 1
    db_session.flush()
    job = db_session.exec(select(AssetGraphExecution)).one()
    job.status = "cancelled"
    job.last_finished_at = None
    job.cancel_requested_at = datetime.now(timezone.utc)
    db_session.add(job)
    db_session.flush()
    assert enqueue_due_brief_refreshes(db_session) == 0


def test_preparation_does_not_require_an_additional_score_history_pass(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.asset_graph.dispatch import single

    monkeypatch.setattr(
        single, "schedule_asset_graph_drain_after_commit", lambda session, **_: None
    )
    _declare(db_session, project, {"record_scores": False})
    assert not [row for row in briefed_types(db_session) if row.project_id == project.id]
    assert [
        row
        for row in briefed_types(db_session, recording_only=False)
        if row.project_id == project.id
    ]
    assert enqueue_due_brief_refreshes(db_session) == 1


def test_prepared_batch_matches_complete_live_briefs_with_shared_windows(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.models.knowledge.entities import EntityRelationship
    from backend.modules.ontology.insights import refresh
    from backend.modules.ontology.insights.brief_read import compute_entity_brief
    from backend.modules.permissions.disclosure import public_disclosure

    people = [_entity(db_session, project, "person", f"Person {i}") for i in range(3)]
    for i in range(14):
        neighbor = _entity(db_session, project, "person", f"Neighbor {i}")
        for person in people[:2]:
            db_session.add(
                EntityRelationship(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    from_entity_id=person.id,
                    to_entity_id=neighbor.id,
                    relationship_type="knows" if i < 12 else "mentions",
                )
            )
    _declare(db_session, project, {})
    actual = refresh.relationship_read_model_type_windows_for_entities
    batches = []

    def capture(*args, **kwargs):
        batches.append(kwargs["entity_ids"])
        return actual(*args, **kwargs)

    monkeypatch.setattr(refresh, "relationship_read_model_type_windows_for_entities", capture)
    _run(db_session, project)
    assert sum(map(len, batches)) == 17
    assert len(batches) == 1
    for snapshot in db_session.exec(select(EntityBriefSnapshot)).all():
        from backend.core.middleware.tenant_context import tenant_scope

        with tenant_scope(project.tenant_id), public_disclosure():
            expected = compute_entity_brief(
                db_session,
                entity=db_session.get(refresh.Entity, snapshot.entity_id),
                project=project,
                score_property=None,
                signal_days=7,
                now=snapshot.as_of,
                include_nearby=True,
            )
        assert snapshot.payload == expected


def test_busy_host_yields_without_losing_prepared_cards(
    db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "person", "Person")
    _declare(db_session, project, {})
    result, calls = _run(db_session, project, should_yield=lambda session: True)
    assert result == {"prepared": 0, "total": 1, "complete": False}
    assert calls[-1] == ("cards_pending", {"items": 0, "total": 1, "force": True})
    assert not db_session.exec(select(EntityBriefSnapshot)).all()
    result, _ = _run(db_session, project, should_yield=lambda session: False)
    assert result == {"prepared": 1, "total": 1, "complete": True}


@pytest.mark.parametrize(
    "priority_asset",
    ["tabular_ontology", "tabular_agent_entities", "network_graph_binary_artifact"],
)
def test_refresh_yields_to_busy_host_and_priority_work(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, priority_asset: str
) -> None:
    from backend.api.ontology import read_cache_refresh
    from backend.modules.asset_graph.assets.entity_brief_refresh import yield_for_foreground

    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda session: True)
    assert yield_for_foreground(db_session)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda session: False)
    assert not yield_for_foreground(db_session)
    job = AssetGraphExecution(
        asset_key=priority_asset,
        tenant_id=project.tenant_id,
        dedupe_key="test-priority",
        status="queued",
        next_attempt_at=datetime.now(timezone.utc),
    )
    db_session.add(job)
    db_session.flush()
    assert yield_for_foreground(db_session)
    job.status = "succeeded"
    db_session.add(job)
    db_session.flush()
    assert not yield_for_foreground(db_session)


@pytest.mark.parametrize("change", ["new_entity", "declaration"])
@pytest.mark.parametrize("status,expected", [("succeeded", 1), ("cancelled", 0)])
def test_new_or_reconfigured_cards_do_not_wait_for_the_next_hourly_refresh(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    status: str,
    expected: int,
) -> None:
    from backend.modules.asset_graph.dispatch import single

    monkeypatch.setattr(
        single, "schedule_asset_graph_drain_after_commit", lambda session, **_: None
    )
    _entity(db_session, project, "person", "Already prepared")
    definition = _declare(db_session, project, {})
    result, _ = _run(db_session, project)
    assert result["complete"]
    assert enqueue_due_brief_refreshes(db_session) == 1
    db_session.flush()
    job = db_session.exec(select(AssetGraphExecution)).one()
    job.status, job.stage = status, "cards_ready"
    job.last_finished_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    db_session.add(job)
    db_session.commit()
    commit_boundary(db_session)
    assert enqueue_due_brief_refreshes(db_session) == 0
    if change == "new_entity":
        _entity(db_session, project, "person", "First visit after the refresh")
    else:
        definition.summary_card = {"brief": {"glance_properties": ["score"]}}
        db_session.add(definition)
    db_session.commit()
    commit_boundary(db_session)
    assert enqueue_due_brief_refreshes(db_session) == expected


def _age(session: Session, hours: float, **values) -> None:
    """Make every card look built ``hours`` ago, past or inside the rebuild floor."""
    for row in session.exec(select(EntityBriefSnapshot)):
        row.as_of = datetime.now(timezone.utc) - timedelta(hours=hours)
        for name, value in values.items():
            setattr(row, name, value)
        session.add(row)
    session.commit()
    commit_boundary(session)


def test_an_unchanged_project_rebuilds_nothing_however_old_its_cards(
    db_session: Session, project: Project
) -> None:
    for index in range(3):
        _entity(db_session, project, "person", f"Person {index}")
    _declare(db_session, project, {})
    _run(db_session, project)
    snapshots = db_session.exec(select(EntityBriefSnapshot)).all()
    assert all(row.inputs_fence for row in snapshots)
    assert all(row.changes_at is None for row in snapshots)
    _age(db_session, 48)
    result, calls = _run(db_session, project)
    assert result == {"prepared": 0, "total": 0, "complete": True}
    assert calls[-1] == ("cards_ready", {"items": 0, "total": 0, "force": True})


def test_a_data_write_rebuilds_cards_once_they_pass_the_rebuild_floor(
    db_session: Session, project: Project
) -> None:
    people = [_entity(db_session, project, "person", f"Person {index}") for index in range(2)]
    _declare(db_session, project, {})
    _run(db_session, project)
    people[0].canonical_name = "Renamed"
    db_session.add(people[0])
    db_session.commit()
    commit_boundary(db_session)
    _age(db_session, 0.5)
    result, _ = _run(db_session, project)
    assert result == {"prepared": 0, "total": 0, "complete": True}, "inside the floor"
    _age(db_session, 2)
    result, _ = _run(db_session, project)
    assert result == {"prepared": 2, "total": 2, "complete": True}
    renamed = next(
        row for row in db_session.exec(select(EntityBriefSnapshot)) if row.entity_id == people[0].id
    )
    assert renamed.payload["canonical_name"] == "Renamed"
    _age(db_session, 2)
    result, _ = _run(db_session, project)
    assert result["prepared"] == 0, "the rebuilt cards carry the current fence"


def test_a_relationship_type_change_rebuilds_cards(db_session: Session, project: Project) -> None:
    from backend.modules.ontology.relationship_types import create_relationship_type

    _entity(db_session, project, "person", "Person")
    _declare(db_session, project, {})
    _run(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person_mentions_person",
        display_name="Mentions",
        from_entity_type="person",
        to_entity_type="person",
        cardinality="many_to_many",
    )
    db_session.commit()
    commit_boundary(db_session)
    _age(db_session, 2)
    result, _ = _run(db_session, project)
    assert result["prepared"] == 1


def test_only_cards_whose_time_window_lapsed_are_rebuilt(
    db_session: Session, project: Project
) -> None:
    people = [_entity(db_session, project, "person", f"Person {index}") for index in range(3)]
    _declare(db_session, project, {})
    _run(db_session, project)
    _age(db_session, 2)
    lapsed = next(
        row for row in db_session.exec(select(EntityBriefSnapshot)) if row.entity_id == people[0].id
    )
    lapsed.changes_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    later = next(
        row for row in db_session.exec(select(EntityBriefSnapshot)) if row.entity_id == people[1].id
    )
    later.changes_at = datetime.now(timezone.utc) + timedelta(days=1)
    db_session.add_all([lapsed, later])
    db_session.commit()
    commit_boundary(db_session)
    result, _ = _run(db_session, project)
    assert result == {"prepared": 1, "total": 1, "complete": True}
    db_session.refresh(lapsed)
    assert lapsed.as_of > datetime.now(timezone.utc) - timedelta(minutes=5)
    assert lapsed.changes_at is None


def test_cards_built_before_change_tracking_are_rebuilt(
    db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "person", "Person")
    _declare(db_session, project, {})
    _run(db_session, project)
    _age(db_session, 2, inputs_fence=None)
    result, _ = _run(db_session, project)
    assert result["prepared"] == 1
