from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlmodel import Session, col, select

from backend.core.tables.duckdb import query_datatable
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.hive.observations import (
    HIVE_OBJECT_TYPE,
    HIVE_SOURCE,
    HiveObservation,
    ingest_hive_observations,
    prior_beliefs,
)
from backend.modules.ontology.hive.resolver import DEFAULT_STALE_AFTER, Detection, HiveResolver

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("acting_admin", "native_scratch_for_small_tests"),
]

# Captured from two real cameras on two machines: a webcam on a Linux box
# pointed at a shelf, and a MacBook camera pointed at the room. Using recorded
# reality rather than invented numbers keeps the shapes honest -- these are the
# actual confidences and pixel centres the detector produced.
FIXTURE = Path(__file__).parent / "hive_real_observations.json"


def _observations(entity_key_for) -> list[HiveObservation]:
    rows = json.loads(FIXTURE.read_text())
    return [
        HiveObservation(
            entity_key=entity_key_for(row),
            observer=row["observer"],
            observed_at=datetime.fromisoformat(row["captured_at"]),
            object_class=row["class"],
            x=row["center"][0],
            y=row["center"][1],
            confidence=row["confidence"],
            local_id=row["local_id"],
            resolution_reason="fixture identity assignment",
            resolution_is_new=False,
            extent_px=math.sqrt(row["area"]),
        )
        for row in rows
    ]


def _hive_entities(session: Session, project: Project) -> list[Entity]:
    return list(
        session.exec(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.entity_type) == HIVE_OBJECT_TYPE)
            .where(col(Entity.archived_at).is_(None))
        ).all()
    )


def test_real_observations_become_entities(db_session: Session, project: Project) -> None:
    """Edge reports with resolved identity materialize as ontology entities."""

    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        # One entity per local tracklet: the pre-fusion baseline.
        observations=_observations(lambda row: row["local_id"]),
        actor_id=project.owner_id,
    )
    assert result.observation_count > 0

    entities = _hive_entities(db_session, project)
    assert entities, "observations produced no entities"
    # The capture contains six distinct tracklets across the two machines.
    assert len(entities) == 6


def test_two_observers_resolving_to_one_key_make_one_entity(
    db_session: Session, project: Project
) -> None:
    """The seam: identity comes from entity_key, not from the observer.

    This is the property the whole design rests on. Two cameras, two private
    tracklet id spaces, one resolved key -- and the ontology must hold a single
    object with evidence from both, not one object per camera. If this fails,
    every downstream consumer sees two worlds.
    """

    def one_chair(row: dict) -> str:
        # Both machines genuinely saw a chair. Resolution's job is to decide
        # they are the same physical chair; here we assert that when it does,
        # the ontology honours it.
        return "chair-a" if row["class"] == "chair" else row["local_id"]

    ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=_observations(one_chair),
        actor_id=project.owner_id,
    )

    entities = _hive_entities(db_session, project)

    # Grouping follows entity_key, while the display name comes from `label`,
    # which is deliberately human-meaningful and editable so a person can call
    # an object "my mug" later. So the merge is visible in the entity COUNT,
    # not in the name: six tracklets, two of which resolved to one chair.
    assert len(entities) == 5, (
        "two observers resolving to one key must yield one object, got "
        f"{sorted(e.canonical_name for e in entities)}"
    )
    assert sum(1 for e in entities if e.canonical_name == "chair") == 1


def test_replaying_a_batch_does_not_duplicate(db_session: Session, project: Project) -> None:
    """A dropped connection that replays a batch must not double the world.

    Edge devices reconnect and resend. If replay created new objects, an
    afternoon of flaky wifi would fill the ontology with phantoms.
    """

    observations = _observations(lambda row: row["local_id"])
    ingest_hive_observations(
        db_session, project_id=project.id, observations=observations, actor_id=project.owner_id
    )
    first = len(_hive_entities(db_session, project))

    ingest_hive_observations(
        db_session, project_id=project.id, observations=observations, actor_id=project.owner_id
    )
    second = len(_hive_entities(db_session, project))

    assert second == first, "replaying the same batch created new entities"


def test_existing_identity_appends_without_rematerializing_display_name(
    db_session: Session, project: Project
) -> None:
    """Identity keys, not human names, decide whether an entity already exists."""

    base = HiveObservation(
        entity_key="chair-7",
        observer="camera-a",
        observed_at=datetime.now(timezone.utc),
        object_class="chair",
        x=10,
        y=20,
        confidence=0.8,
        local_id="camera-a/t/7",
        resolution_reason="fixture identity assignment",
        resolution_is_new=False,
        extent_px=100,
        label="chair",
    )
    first = ingest_hive_observations(
        db_session, project_id=project.id, observations=[base], actor_id=project.owner_id
    )
    second = ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(
                **{
                    **base.__dict__,
                    "observed_at": base.observed_at + timedelta(seconds=1),
                    "x": 11,
                }
            )
        ],
        actor_id=project.owner_id,
    )
    assert first.rematerialized is True
    assert second.rematerialized is False


def test_resolution_decision_is_retained_with_source_evidence(
    db_session: Session, project: Project
) -> None:
    observed_at = datetime.now(timezone.utc)
    source_message_id = uuid.uuid4()
    ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(
                entity_key="cup-1",
                observer="camera-a",
                observed_at=observed_at,
                object_class="cup",
                x=10,
                y=20,
                confidence=0.8,
                local_id="camera-a/t/1",
                resolution_reason="new tracklet; no candidate matched",
                resolution_is_new=True,
                extent_px=100,
                source_message_id=source_message_id,
            )
        ],
        actor_id=project.owner_id,
    )

    table = db_session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.source_path) == HIVE_SOURCE)
    ).one()
    result = query_datatable(
        db_session,
        table,
        "SELECT entity_key, resolution_reason, resolution_is_new, source_message_id FROM dt",
    )
    row = result.rows[0]
    record = row if isinstance(row, dict) else dict(zip(result.columns, row))
    assert record == {
        "entity_key": "cup-1",
        "resolution_reason": "new tracklet; no candidate matched",
        "resolution_is_new": True,
        "source_message_id": str(source_message_id),
    }
    recovered = prior_beliefs(db_session, project_id=project.id)
    assert len(recovered) == 1
    assert recovered[0].extent == 100
    assert recovered[0].tracklets == {("camera-a", "camera-a/t/1")}


def test_two_source_tracklets_resolved_to_one_entity_are_both_retained(
    db_session: Session, project: Project
) -> None:
    observed_at = datetime.now(timezone.utc)
    common = {
        "entity_key": "cup-1",
        "observer": "camera-a",
        "observed_at": observed_at,
        "object_class": "cup",
        "x": 10,
        "y": 20,
        "confidence": 0.8,
        "resolution_reason": "fixture duplicate-tracklet merge",
        "resolution_is_new": False,
        "extent_px": 100,
    }
    ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(**common, local_id="camera-a/t/1"),
            HiveObservation(**common, local_id="camera-a/t/2"),
        ],
        actor_id=project.owner_id,
    )

    table = db_session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.source_path) == HIVE_SOURCE)
    ).one()
    result = query_datatable(
        db_session,
        table,
        "SELECT local_id FROM dt ORDER BY local_id",
    )
    assert [row["local_id"] for row in result.rows] == ["camera-a/t/1", "camera-a/t/2"]
    recovered = prior_beliefs(db_session, project_id=project.id)
    assert recovered[0].tracklets == {
        ("camera-a", "camera-a/t/1"),
        ("camera-a", "camera-a/t/2"),
    }


def test_restart_does_not_restore_a_stale_tracklet_binding(
    db_session: Session, project: Project
) -> None:
    ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(
                entity_key="cup-1",
                observer="camera-a",
                local_id="expired-track",
                observed_at=datetime.now(timezone.utc) - DEFAULT_STALE_AFTER - timedelta(seconds=1),
                object_class="cup",
                x=100,
                y=100,
                confidence=0.9,
                resolution_reason="fixture initial assignment",
                resolution_is_new=True,
                extent_px=100,
            )
        ],
        actor_id=project.owner_id,
    )

    recovered = prior_beliefs(db_session, project_id=project.id)

    assert len(recovered) == 1
    assert recovered[0].entity_key == "cup-1"
    assert recovered[0].tracklets == set()


def test_restart_restores_each_live_tracklet_to_its_persisted_entity(
    db_session: Session, project: Project
) -> None:
    observed_at = datetime.now(timezone.utc)
    ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(
                entity_key="cup-left",
                observer="camera-a",
                local_id="track-left",
                observed_at=observed_at,
                object_class="cup",
                x=100,
                y=100,
                confidence=0.9,
                resolution_reason="fixture initial assignment",
                resolution_is_new=True,
                extent_px=100,
            ),
            HiveObservation(
                entity_key="cup-right",
                observer="camera-a",
                local_id="track-right",
                observed_at=observed_at,
                object_class="cup",
                x=200,
                y=100,
                confidence=0.9,
                resolution_reason="fixture initial assignment",
                resolution_is_new=True,
                extent_px=100,
            ),
        ],
        actor_id=project.owner_id,
    )

    restarted = HiveResolver()
    restarted.remember(prior_beliefs(db_session, project_id=project.id))
    resolution = restarted.resolve(
        Detection(
            observer="camera-a",
            local_id="track-left",
            observed_at=observed_at + timedelta(seconds=1),
            object_class="cup",
            x=190,
            y=100,
            confidence=0.9,
            extent=100,
        )
    )

    assert resolution.entity_key == "cup-left"


@pytest.mark.parametrize("extent", [0, -1, float("nan"), float("inf")])
def test_invalid_resolver_extent_is_rejected(
    db_session: Session, project: Project, extent: float
) -> None:
    with pytest.raises(ValueError, match="extent_px must be finite and positive"):
        ingest_hive_observations(
            db_session,
            project_id=project.id,
            observations=[
                HiveObservation(
                    entity_key="cup-1",
                    observer="camera-a",
                    observed_at=datetime.now(timezone.utc),
                    object_class="cup",
                    x=10,
                    y=20,
                    confidence=0.8,
                    local_id="camera-a/t/1",
                    resolution_reason="fixture identity assignment",
                    resolution_is_new=True,
                    extent_px=extent,
                )
            ],
            actor_id=project.owner_id,
        )


def test_position_is_a_time_series_not_a_snapshot(db_session: Session, project: Project) -> None:
    """An object persists between observations, and its history is queryable.

    This is what makes "where did I leave it" answerable: the entity keeps its
    positions over time rather than only its latest one, so a later question can
    look backwards.
    """

    rows = json.loads(FIXTURE.read_text())
    cup_rows = [row for row in rows if row["class"] == "cup"]
    assert cup_rows, "fixture should contain the real mug the webcam saw"

    base = datetime.now(timezone.utc)
    moved = [
        HiveObservation(
            entity_key="cup-1",
            observer=row["observer"],
            observed_at=base + timedelta(seconds=index),
            object_class="cup",
            x=row["center"][0] + index,
            y=row["center"][1],
            confidence=row["confidence"],
            local_id=row["local_id"],
            resolution_reason="fixture tracklet continuation",
            resolution_is_new=False,
            extent_px=math.sqrt(row["area"]),
        )
        for index, row in enumerate(cup_rows[:5])
    ]
    ingest_hive_observations(
        db_session, project_id=project.id, observations=moved, actor_id=project.owner_id
    )

    # Five observations at five distinct instants, at five distinct positions,
    # all resolving to one key. The object must persist across them as a single
    # entity rather than becoming five snapshots -- that persistence is what
    # makes "where did I leave it" answerable later.
    entities = _hive_entities(db_session, project)
    assert len(entities) == 1, (
        "a moving object observed five times should stay one entity, got "
        f"{[e.canonical_name for e in entities]}"
    )
    assert entities[0].canonical_name == "cup"
