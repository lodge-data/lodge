"""Batch presence checks preserve canonical, bucketed score histories."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.insights.service import BRIEF_SCORE_PROPERTY, brief_score_trend
from backend.modules.ontology.insights.trend_batch import brief_score_trends_batch
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.tests.integration.ontology.test_entity_brief_window import _entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _point(session, entity, at, value, **kwargs):
    insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name=BRIEF_SCORE_PROPERTY,
        observed_at=at,
        value=value,
        value_type="number",
        evidence="Recorded score",
        actor_id=None,
        **kwargs,
    )


def test_batch_trends_equal_direct_reads_for_sparse_points_and_intervals(
    db_session: Session, project: Project
) -> None:
    now = datetime.now(timezone.utc)
    empty = _entity(db_session, project, "place", "Unobserved")
    points = _entity(db_session, project, "place", "Daily scores")
    interval = _entity(db_session, project, "place", "Active interval")
    historical = _entity(db_session, project, "place", "Old history")
    _point(db_session, points, now - timedelta(days=2), 20)
    _point(db_session, points, now - timedelta(days=2, minutes=1), 40)
    _point(db_session, points, now - timedelta(days=1), 50)
    _point(
        db_session,
        interval,
        now,
        70,
        valid_from=now - timedelta(days=10),
        valid_to=now + timedelta(days=1),
    )
    _point(db_session, historical, now - timedelta(days=30), 90)
    db_session.commit()
    entities = [empty, points, interval, historical]
    expected = {
        entity.id: brief_score_trend(db_session, entity=entity, now=now) for entity in entities
    }
    assert (
        brief_score_trends_batch(db_session, project=project, entities=entities, now=now)
        == expected
    )
    assert expected[empty.id]["points"] == []
    assert expected[historical.id]["points"] == []
    assert expected[points.id]["delta"] == 20
    assert len(expected[interval.id]["points"]) == 1


def test_batch_preserves_score_history_owned_by_an_activated_source_revision(
    db_session: Session, project: Project
) -> None:
    import backend.modules.ontology.identity_resolution as ir
    from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

    now = datetime.now(timezone.utc)
    revision, keepers, members = _merge_pairs(db_session, project, pairs=1)
    _point(db_session, members[0], now - timedelta(days=1), 30)
    db_session.commit()
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    expected = brief_score_trend(db_session, entity=keepers[0], now=now)
    assert expected["points"]
    result = brief_score_trends_batch(db_session, project=project, entities=keepers, now=now)
    assert result[keepers[0].id] == expected


def test_empty_batch_histories_do_not_grow_queries_per_card(
    db_session: Session, project: Project
) -> None:
    entities = [_entity(db_session, project, "place", f"Unobserved {i}") for i in range(20)]
    db_session.commit()
    # Match the worker: its batch entities are freshly loaded in this transaction.
    db_session.refresh(project)
    for entity in entities:
        db_session.refresh(entity)
    queries = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        queries.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        result = brief_score_trends_batch(
            db_session, project=project, entities=entities, now=datetime.now(timezone.utc)
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert len(result) == 20
    assert all(not trend["points"] for trend in result.values())
    assert len(queries) <= 5, queries
