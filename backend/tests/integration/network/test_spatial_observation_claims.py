from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.models.projects.projects import Project
from backend.modules.asset_locators import datatable_row_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.hive.observations import (
    HiveObservation,
    ingest_hive_observations,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_REJECTED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.frame_graph import latest_frame_transforms
from backend.modules.ontology.spatial.placements import set_frame_transform
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


@pytest.mark.usefixtures("acting_admin")
def test_hive_preserves_competing_same_time_positions_and_selects_confidence(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    observed_at = datetime(2026, 8, 20, 17, 0, tzinfo=timezone.utc)

    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            _hive_observation(
                observer="camera-1",
                local_id="track-7",
                observed_at=observed_at,
                room_id=room.id,
                x_m=1.0,
                confidence=0.61,
            ),
            _hive_observation(
                observer="camera-2",
                local_id="track-19",
                observed_at=observed_at,
                room_id=room.id,
                x_m=1.4,
                confidence=0.94,
            ),
        ],
        actor_id=project.owner_id,
    )

    claims = list(
        db_session.exec(
            select(SpatialFrameTransform)
            .where(col(SpatialFrameTransform.site_model_id) == model.id)
            .order_by(col(SpatialFrameTransform.confidence))
        ).all()
    )
    current = latest_frame_transforms(db_session, model=model, as_of=observed_at)

    assert result.spatial_projection_count == 2
    assert len(claims) == 2
    assert claims[0].observed_at == claims[1].observed_at == observed_at
    assert claims[0].claim_fingerprint != claims[1].claim_fingerprint
    assert claims[0].source_locator != claims[1].source_locator
    assert all(set(row.source_locator or {}) == {"row_key", "identity"} for row in claims)
    assert {row.source_locator["identity"]["observer"] for row in claims} == {
        "camera-1",
        "camera-2",
    }
    assert len(current) == 1
    assert current[0].id == claims[1].id
    assert current[0].x_m == 1.4


def test_spatial_claim_replay_is_idempotent_and_manual_correction_is_reversible(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_asset_id, mug = _observed_mug(db_session, project)
    observed_at = datetime(2026, 8, 20, 18, 0, tzinfo=timezone.utc)

    accepted_run, accepted = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="camera-1/track-1/2026-08-20T18:00:00Z",
        confidence=0.9,
    )
    original = set_frame_transform(
        db_session,
        model=model,
        child=mug,
        parent=room,
        position_m=(1.0, 0.0, 0.8),
        observed_at=observed_at,
        projection_envelope=accepted,
    )
    complete_projection_run(db_session, accepted_run)

    replay_run, replay = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="camera-1/track-1/2026-08-20T18:00:00Z",
        confidence=0.9,
    )
    assert (
        set_frame_transform(
            db_session,
            model=model,
            child=mug,
            parent=room,
            position_m=(1.0, 0.0, 0.8),
            observed_at=observed_at,
            projection_envelope=replay,
        ).id
        == original.id
    )
    with pytest.raises(ValueError, match="cannot be rewritten"):
        set_frame_transform(
            db_session,
            model=model,
            child=mug,
            parent=room,
            position_m=(8.0, 0.0, 0.8),
            observed_at=observed_at,
            projection_envelope=replay,
        )
    complete_projection_run(db_session, replay_run)

    rejected_run, rejected = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="operator/rejected",
        confidence=1.0,
        review_status=REVIEW_STATUS_REJECTED,
    )
    rejected_claim = set_frame_transform(
        db_session,
        model=model,
        child=mug,
        parent=room,
        position_m=(5.0, 0.0, 0.8),
        observed_at=observed_at,
        projection_envelope=rejected,
    )
    complete_projection_run(db_session, rejected_run)
    assert latest_frame_transforms(db_session, model=model, as_of=observed_at)[0].id == original.id

    manual_run, manual = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="operator/correction-1",
        confidence=0.5,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    correction = set_frame_transform(
        db_session,
        model=model,
        child=mug,
        parent=room,
        position_m=(1.2, 0.0, 0.8),
        observed_at=observed_at,
        projection_envelope=manual,
    )
    complete_projection_run(db_session, manual_run)
    assert (
        latest_frame_transforms(db_session, model=model, as_of=observed_at)[0].id == correction.id
    )

    reversal_run, reversal = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="operator/correction-2",
        confidence=0.5,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    reversed_correction = set_frame_transform(
        db_session,
        model=model,
        child=mug,
        parent=room,
        position_m=(1.0, 0.0, 0.8),
        observed_at=observed_at,
        projection_envelope=reversal,
    )
    complete_projection_run(db_session, reversal_run)
    assert (
        latest_frame_transforms(db_session, model=model, as_of=observed_at)[0].id
        == reversed_correction.id
    )
    persisted_ids = set(
        db_session.exec(
            select(SpatialFrameTransform.id).where(
                col(SpatialFrameTransform.child_entity_id) == mug.id
            )
        ).all()
    )
    assert persisted_ids == {
        original.id,
        rejected_claim.id,
        correction.id,
        reversed_correction.id,
    }


def test_spatial_claim_identity_normalizes_equivalent_instants_and_rejects_naive_time(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_asset_id, mug = _observed_mug(db_session, project)

    first_run, first_envelope = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="camera-1/track-1/same-instant",
        confidence=0.9,
    )
    original = set_frame_transform(
        db_session,
        model=model,
        child=mug,
        parent=room,
        position_m=(1.0, 0.0, 0.8),
        observed_at=datetime(2026, 8, 20, 13, 0, tzinfo=timezone(timedelta(hours=-5))),
        projection_envelope=first_envelope,
    )
    complete_projection_run(db_session, first_run)

    replay_run, replay_envelope = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="camera-1/track-1/same-instant",
        confidence=0.9,
    )
    replay = set_frame_transform(
        db_session,
        model=model,
        child=mug,
        parent=room,
        position_m=(1.0, 0.0, 0.8),
        observed_at=datetime(2026, 8, 20, 18, 0, tzinfo=timezone.utc),
        projection_envelope=replay_envelope,
    )
    complete_projection_run(db_session, replay_run)

    assert replay.id == original.id
    assert replay.observed_at == datetime(2026, 8, 20, 18, 0, tzinfo=timezone.utc)
    assert (
        len(
            db_session.exec(
                select(SpatialFrameTransform).where(
                    col(SpatialFrameTransform.child_entity_id) == mug.id
                )
            ).all()
        )
        == 1
    )

    _invalid_run, invalid_envelope = _claim_envelope(
        db_session,
        project,
        source_asset_id=source_asset_id,
        row_key="camera-1/track-1/naive-time",
        confidence=0.9,
    )
    with pytest.raises(ValueError, match="must include a timezone"):
        set_frame_transform(
            db_session,
            model=model,
            child=mug,
            parent=room,
            position_m=(1.0, 0.0, 0.8),
            observed_at=datetime(2026, 8, 20, 18, 0),
            projection_envelope=invalid_envelope,
        )


def _hive_observation(
    *,
    observer: str,
    local_id: str,
    observed_at: datetime,
    room_id: uuid.UUID,
    x_m: float,
    confidence: float,
) -> HiveObservation:
    return HiveObservation(
        entity_key="mug-1",
        observer=observer,
        observed_at=observed_at,
        object_class="mug",
        x=320,
        y=240,
        confidence=confidence,
        local_id=local_id,
        resolution_reason="test resolver joined corroborating observations",
        resolution_is_new=observer == "camera-1",
        extent_px=100,
        spatial_frame_entity_id=room_id,
        local_x_m=x_m,
        local_y_m=0.5,
        local_z_m=0.8,
    )


def _observed_mug(session: Session, project: Project) -> tuple[uuid.UUID, Entity]:
    source_asset_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_asset_id,
        trigger_kind="test",
        projector_id="test_claims",
        write_scope=f"test:{source_asset_id}",
    )
    mug = create_entity(
        session,
        project.id,
        "hive_object",
        "Observed mug",
        projection_envelope=envelope,
    )
    complete_projection_run(session, run)
    return source_asset_id, mug


def _claim_envelope(
    session: Session,
    project: Project,
    *,
    source_asset_id: uuid.UUID,
    row_key: str,
    confidence: float,
    review_status: str = "accepted",
):
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=source_asset_id,
        source_locator=datatable_row_locator(row_key=row_key),
        trigger_kind="test",
        projector_id="test_claims",
        write_scope=f"test:{source_asset_id}",
        confidence=confidence,
        review_status=review_status,
    )
    return run, replace(envelope, confidence=confidence, review_status=review_status)
