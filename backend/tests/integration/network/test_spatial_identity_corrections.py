from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.registry.core import create_entity
from backend.core.tables.duckdb import query_datatable
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_locators import datatable_row_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.hive.observations import HiveObservation, ingest_hive_observations
from backend.modules.ontology.observations.identity_corrections import (
    correct_observation_identity,
)
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.frame_graph import latest_frame_transforms
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    project_spatial_observations,
)
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def test_source_identity_reassignment_moves_claim_and_rollback_restores_it(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_asset_id = uuid.uuid4()
    entity_run, entity_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_asset_id,
        trigger_kind="test",
        projector_id="test_entities",
        write_scope=f"test:{source_asset_id}",
    )
    original = create_entity(
        db_session,
        project.id,
        "hive_object",
        "Original mug identity",
        projection_envelope=entity_envelope,
    )
    corrected = create_entity(
        db_session,
        project.id,
        "hive_object",
        "Corrected mug identity",
        projection_envelope=entity_envelope,
    )
    complete_projection_run(db_session, entity_run)
    observed_at = datetime(2026, 8, 20, 19, 0, tzinfo=timezone.utc)
    locator = datatable_row_locator(
        row_key="camera-1/track-1/2026-08-20T19:00:00Z",
        identity={
            "observer": "camera-1",
            "local_id": "track-1",
            "observed_at": observed_at.isoformat(),
        },
    )

    def project_claim(entity_id: uuid.UUID) -> None:
        assert (
            project_spatial_observations(
                db_session,
                project_id=project.id,
                source_asset_id=source_asset_id,
                observations=[
                    SpatialObservation(
                        entity_id=entity_id,
                        frame_entity_id=room.id,
                        x_m=1.0,
                        y_m=0.5,
                        z_m=0.8,
                        observed_at=observed_at,
                        confidence=0.9,
                        source_locator=locator,
                    )
                ],
                projector_id="test_identity_correction",
            )
            == 1
        )

    project_claim(original.id)
    project_claim(corrected.id)
    claims = list(
        db_session.exec(
            select(SpatialFrameTransform)
            .where(col(SpatialFrameTransform.site_model_id) == model.id)
            .order_by(col(SpatialFrameTransform.created_at), col(SpatialFrameTransform.id))
        ).all()
    )
    assert [(row.child_entity_id, row.review_status) for row in claims] == [
        (original.id, "superseded"),
        (corrected.id, "accepted"),
    ]
    assert latest_frame_transforms(db_session, model=model, as_of=observed_at)[0].id == claims[1].id

    project_claim(original.id)
    db_session.expire_all()
    restored = list(
        db_session.exec(
            select(SpatialFrameTransform)
            .where(col(SpatialFrameTransform.site_model_id) == model.id)
            .order_by(col(SpatialFrameTransform.created_at), col(SpatialFrameTransform.id))
        ).all()
    )
    assert [(row.child_entity_id, row.review_status) for row in restored] == [
        (original.id, "accepted"),
        (corrected.id, "superseded"),
    ]
    assert {row.id for row in restored} == {row.id for row in claims}
    assert (
        latest_frame_transforms(db_session, model=model, as_of=observed_at)[0].id == restored[0].id
    )


def test_source_assignment_rejects_two_entities_for_equivalent_instants(
    db_session: Session,
    project: Project,
) -> None:
    room, _model = _ready_room_model(db_session, project)
    source_asset_id = uuid.uuid4()
    entity_run, entity_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_asset_id,
        trigger_kind="test",
        projector_id="test_entities",
        write_scope=f"test:{source_asset_id}",
    )
    first = create_entity(
        db_session, project.id, "hive_object", "First", projection_envelope=entity_envelope
    )
    second = create_entity(
        db_session, project.id, "hive_object", "Second", projection_envelope=entity_envelope
    )
    complete_projection_run(db_session, entity_run)
    locator = {"row_key": "same-source"}

    with pytest.raises(ValueError, match="cannot resolve to multiple entities"):
        project_spatial_observations(
            db_session,
            project_id=project.id,
            source_asset_id=source_asset_id,
            observations=[
                SpatialObservation(
                    entity_id=first.id,
                    frame_entity_id=room.id,
                    x_m=1,
                    y_m=1,
                    z_m=1,
                    observed_at=datetime(2026, 8, 20, 13, tzinfo=timezone(timedelta(hours=-5))),
                    source_locator=locator,
                ),
                SpatialObservation(
                    entity_id=second.id,
                    frame_entity_id=room.id,
                    x_m=1,
                    y_m=1,
                    z_m=1,
                    observed_at=datetime(2026, 8, 20, 18, tzinfo=timezone.utc),
                    source_locator=locator,
                ),
            ],
        )


@pytest.mark.usefixtures("acting_admin")
def test_observation_correction_rebuilds_entities_and_spatial_claims(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    first_seen = datetime(2026, 8, 20, 20, 0, tzinfo=timezone.utc)
    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            _observation("mug-a", "Mug A", "track-a-1", first_seen, room.id, 1.0),
            _observation("mug-a", "Mug A", "track-a-2", first_seen.replace(minute=1), room.id, 1.2),
            _observation("mug-b", "Mug B", "track-b-1", first_seen.replace(minute=2), room.id, 2.0),
        ],
        actor_id=project.owner_id,
    )
    entities = {
        entity.canonical_name: entity
        for entity in db_session.exec(
            select(Entity).where(col(Entity.project_id) == project.id)
        ).all()
        if entity.canonical_name in {"Mug A", "Mug B"}
    }
    original_ids = {name: entity.id for name, entity in entities.items()}
    table = db_session.get(DataTable, result.datatable_id)
    assert table is not None
    original_transaction_id = table.live_transaction_id
    with pytest.raises(ValueError, match="matched 1 rows; expected exactly 2"):
        _correct(
            db_session,
            project,
            result.datatable_id,
            result.mapping_id,
            current="mug-a",
            corrected="mug-b",
            expected_row_count=2,
            reason="deliberately wrong assertion",
        )
    assert table.live_transaction_id == original_transaction_id

    correction = _correct(
        db_session,
        project,
        result.datatable_id,
        result.mapping_id,
        current="mug-a",
        corrected="mug-b",
        expected_row_count=1,
        reason="track-a-1 was visually confirmed as Mug B",
    )
    assert correction.corrected_row_count == 1
    assert correction.spatial_projection_count == 1
    assert query_datatable(
        db_session,
        table,
        "SELECT entity_key FROM dt WHERE local_id = ?",
        params=["track-a-1"],
    ).rows == [{"entity_key": "mug-b"}]
    assert query_datatable(
        db_session,
        table,
        "SELECT entity_key FROM dt WHERE local_id = ?",
        params=["track-a-1"],
        transaction_id=original_transaction_id,
    ).rows == [{"entity_key": "mug-a"}]

    corrected_source_claims = _source_claims(db_session, model.id)
    assert {(claim.child_entity_id, claim.review_status) for claim in corrected_source_claims} == {
        (original_ids["Mug A"], "superseded"),
        (original_ids["Mug B"], "accepted"),
    }

    rollback = _correct(
        db_session,
        project,
        result.datatable_id,
        result.mapping_id,
        current="mug-b",
        corrected="mug-a",
        expected_row_count=1,
        reason="rollback the prior tracklet reassignment",
    )
    assert rollback.transaction_id != correction.transaction_id
    db_session.expire_all()
    restored_entities = {
        entity.canonical_name: entity.id
        for entity in db_session.exec(
            select(Entity).where(col(Entity.project_id) == project.id)
        ).all()
        if entity.canonical_name in {"Mug A", "Mug B"} and entity.archived_at is None
    }
    assert restored_entities == original_ids
    restored_source_claims = _source_claims(db_session, model.id)
    assert {claim.id for claim in restored_source_claims} == {
        claim.id for claim in corrected_source_claims
    }
    assert {(claim.child_entity_id, claim.review_status) for claim in restored_source_claims} == {
        (original_ids["Mug A"], "accepted"),
        (original_ids["Mug B"], "superseded"),
    }


def _correct(
    session: Session,
    project: Project,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    *,
    current: str,
    corrected: str,
    expected_row_count: int,
    reason: str,
):
    return correct_observation_identity(
        session,
        project_id=project.id,
        datatable_id=datatable_id,
        mapping_id=mapping_id,
        source_match={"observer": "camera-1", "local_id": "track-a-1"},
        expected_current_identity={"entity_key": current},
        corrected_identity={"entity_key": corrected},
        expected_row_count=expected_row_count,
        reason=reason,
        actor_id=project.owner_id,
    )


def _source_claims(session: Session, model_id: uuid.UUID) -> list[SpatialFrameTransform]:
    claims = session.exec(
        select(SpatialFrameTransform).where(col(SpatialFrameTransform.site_model_id) == model_id)
    ).all()
    return [
        claim
        for claim in claims
        if (claim.source_locator or {}).get("identity", {}).get("local_id") == "track-a-1"
    ]


def _observation(
    entity_key: str,
    label: str,
    local_id: str,
    observed_at: datetime,
    room_id: uuid.UUID,
    x_m: float,
) -> HiveObservation:
    return HiveObservation(
        entity_key=entity_key,
        observer="camera-1",
        observed_at=observed_at,
        object_class="mug",
        x=320,
        y=240,
        confidence=0.9,
        local_id=local_id,
        label=label,
        resolution_reason="test resolver identity assignment",
        resolution_is_new=local_id.endswith("1"),
        extent_px=100,
        spatial_frame_entity_id=room_id,
        local_x_m=x_m,
        local_y_m=0.5,
        local_z_m=0.8,
    )
