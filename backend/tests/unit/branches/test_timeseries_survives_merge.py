"""Time-series timelines must survive an entity merge, and be recommended.

Two failures this pins:

1. Merging two source records for one person must not orphan the loser's
   timeline while the graph looks correct -- wrong data behind a
   right-looking picture. A merge leaves each observation on the entity that
   recorded it, and the survivor's timeline reads through membership.
2. The uniqueness key was (entity, property), so a merged entity could not
   even REPRESENT one timeline per contributing source.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.api.tabular_ontology.profiles import _looks_time_dependent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
    list_direct_observations,
)
from backend.modules.ontology.timeseries.service import read_entity_timeseries
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.unit


class _Table:
    def __init__(self, columns: list[str]) -> None:
        self.columns = [{"name": c, "type": "TEXT"} for c in columns]


def test_repeating_rows_with_a_time_column_recommend_time_series() -> None:
    # A roster shape: several rows per coach and a season column.
    table = _Table(["source_unique_id", "season_end_year", "position", "school"])
    assert _looks_time_dependent(table, 40_000, 180_000) is True


def test_one_row_per_subject_is_not_time_dependent() -> None:
    """A curated list is not history, even with a date column."""
    table = _Table(["company_id", "founded_date", "name"])
    assert _looks_time_dependent(table, 1_000, 1_000) is False


def test_repeating_rows_without_a_time_column_are_not_time_dependent() -> None:
    """Conservative: repeats alone could be plain duplicates."""
    table = _Table(["person_id", "email", "phone"])
    assert _looks_time_dependent(table, 500, 5_000) is False


def test_barely_repeating_rows_are_not_time_dependent() -> None:
    table = _Table(["person_id", "season"])
    assert _looks_time_dependent(table, 950, 1_000) is False


def test_missing_identity_count_never_recommends() -> None:
    table = _Table(["person_id", "season"])
    assert _looks_time_dependent(table, None, 1_000) is False
    assert _looks_time_dependent(table, 0, 1_000) is False


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties={},
    )


def _merge(session: Session, project: Project, keeper: Entity, victim: Entity) -> None:
    with system_scope(session):
        merge_entity_batch(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[victim.id],
            actor_id=None,
            canonical_name=None,
            note="same person",
        )
    session.flush()
    session.expire_all()


def _read(session: Session, project: Project, entity_id: uuid.UUID):
    entity = session.get(Entity, entity_id)
    assert entity is not None
    return read_entity_timeseries(
        session,
        entity=entity,
        property_name="location",
        tenant_id=project.tenant_id,
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end=datetime(2026, 12, 31, tzinfo=timezone.utc),
        limit=100,
    )


def test_merged_entity_reads_the_duplicates_timeline(
    db_session: Session,
    project: Project,
) -> None:
    """The survivor's timeline carries history recorded on the duplicate.

    The observations stay on the entity that recorded them; the read follows
    membership, so a merge loses no history and rewrites none.
    """
    keeper = _entity(project, "Keeper")
    victim = _entity(project, "Victim")
    db_session.add_all([keeper, victim])
    db_session.flush()
    keeper_id, victim_id = keeper.id, victim.id
    for entity, month, value in ((keeper, 3, "Austin"), (victim, 6, "Denver")):
        insert_entity_timeseries_observation(
            db_session,
            entity=entity,
            property_name="location",
            observed_at=datetime(2026, month, 1, tzinfo=timezone.utc),
            value=value,
            value_type="string",
            evidence=f"Recorded for {entity.canonical_name}.",
            actor_id=None,
            idempotency_key=f"location-{month}",
        )

    _merge(db_session, project, keeper, victim)

    assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
        victim_id: keeper_id
    }
    stored = {
        row.value: row.entity_id for row in db_session.scalars(select(EntityTimeSeriesObservation))
    }
    assert stored == {"Austin": keeper_id, "Denver": victim_id}
    series = _read(db_session, project, keeper_id)
    assert [point["value"] for point in series.points] == ["Austin", "Denver"]


def test_merged_entity_reads_replayed_observations_once(
    db_session: Session,
    project: Project,
) -> None:
    """One source assertion recorded on both duplicates is one point on the survivor."""
    keeper = _entity(project, "Keeper")
    victim = _entity(project, "Victim")
    db_session.add_all([keeper, victim])
    db_session.flush()
    keeper_id = keeper.id
    values = {
        "property_name": "location",
        "observed_at": datetime(2026, 8, 31, tzinfo=timezone.utc),
        "value": "Austin",
        "value_type": "string",
        "evidence": "Same source assertion on duplicate entities.",
        "actor_id": None,
        "idempotency_key": "same-source-location",
    }
    insert_entity_timeseries_observation(db_session, entity=keeper, **values)
    insert_entity_timeseries_observation(db_session, entity=victim, **values)

    _merge(db_session, project, keeper, victim)

    assert len(list(db_session.scalars(select(EntityTimeSeriesObservation)).all())) == 2
    series = _read(db_session, project, keeper_id)
    assert [point["value"] for point in series.points] == ["Austin"]


def test_a_limited_read_fills_its_limit_after_replays_collapse(
    db_session: Session,
    project: Project,
) -> None:
    """The limit counts points the caller receives, not stored replays."""
    keeper = _entity(project, "Keeper")
    victim = _entity(project, "Victim")
    db_session.add_all([keeper, victim])
    db_session.flush()
    keeper_id = keeper.id
    replay = {
        "property_name": "location",
        "observed_at": datetime(2026, 2, 1, tzinfo=timezone.utc),
        "value": "Austin",
        "value_type": "string",
        "evidence": "Same source assertion on duplicate entities.",
        "actor_id": None,
        "idempotency_key": "replayed-location",
    }
    insert_entity_timeseries_observation(db_session, entity=keeper, **replay)
    insert_entity_timeseries_observation(db_session, entity=victim, **replay)
    insert_entity_timeseries_observation(
        db_session,
        entity=victim,
        property_name="location",
        observed_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
        value="Denver",
        value_type="string",
        evidence="Later move.",
        actor_id=None,
        idempotency_key="later-location",
    )

    _merge(db_session, project, keeper, victim)

    rows = list_direct_observations(
        db_session,
        entity_ids=[keeper_id],
        tenant_id=project.tenant_id,
        property_name="location",
        limit=2,
    )
    assert [(row.entity_id, row.value) for row in rows] == [
        (keeper_id, "Austin"),
        (keeper_id, "Denver"),
    ]


def test_uniqueness_key_includes_the_source() -> None:
    """A merged entity needs one ref PER contributing source."""
    from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef

    indexes = {
        ix.name: [c.name for c in ix.columns]
        for ix in EntityTimeSeriesPropertyRef.__table__.indexes
    }
    key = indexes.get("ix_entity_ts_refs_entity_property_source")
    assert key is not None, "the source-aware unique index must exist"
    assert "entity_id" in key and "property_name" in key
    assert "mapping_id" in key and "identity_filter_key" in key
    assert "ix_entity_ts_refs_entity_property" not in indexes, (
        "the old (entity, property) unique index must be gone: it makes a "
        "merged entity's multi-source history unrepresentable"
    )
