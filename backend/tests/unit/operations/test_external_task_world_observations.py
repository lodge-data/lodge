from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskStatus
from backend.modules.ontology.operations.external_task_world_inputs import (
    world_snapshot_entity_ids,
)
from backend.modules.ontology.operations.resource_task_external import _project_observations


@pytest.fixture(autouse=True)
def _skip_evidence_database_write(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.persist_spatial_evidence",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external."
        "persist_spatial_coverage_evidence",
        lambda *_args, **_kwargs: None,
    )


def _snapshot(*entity_ids: str) -> SpatialWorldSnapshot:
    return SpatialWorldSnapshot(
        project_id=uuid.uuid4(),
        site_model_id=uuid.uuid4(),
        content_hash="a" * 64,
        snapshot={"entities": [{"id": entity_id} for entity_id in entity_ids]},
        entity_count=len(entity_ids),
        relationship_count=0,
    )


def test_complete_snapshot_identity_scope_includes_non_role_entities() -> None:
    role_id = uuid.uuid4()
    observed_fixture_id = uuid.uuid4()
    root_id = uuid.uuid4()

    assert world_snapshot_entity_ids(
        _snapshot(str(root_id), str(role_id), str(observed_fixture_id))
    ) == {root_id, role_id, observed_fixture_id}


@pytest.mark.parametrize(
    "entities",
    [
        [],
        [{"id": "not-a-uuid"}],
        [{"id": str(uuid.uuid4())}, {"name": "missing identity"}],
    ],
)
def test_snapshot_identity_scope_rejects_incomplete_entities(entities: list[dict]) -> None:
    snapshot = _snapshot(str(uuid.uuid4()))
    snapshot.snapshot["entities"] = entities

    with pytest.raises(OperationValidationError, match="snapshot has"):
        world_snapshot_entity_ids(snapshot)


def test_snapshot_identity_scope_rejects_duplicate_entities() -> None:
    entity_id = str(uuid.uuid4())

    with pytest.raises(OperationValidationError, match="duplicate"):
        world_snapshot_entity_ids(_snapshot(entity_id, entity_id))


def test_non_role_snapshot_entity_projects_through_existing_spatial_path(monkeypatch) -> None:
    root_id = uuid.uuid4()
    role_id = uuid.uuid4()
    fixture_id = uuid.uuid4()
    snapshot = _snapshot(str(root_id), str(role_id), str(fixture_id))
    captured: list = []

    def project(_session, **kwargs):
        captured.extend(kwargs["observations"])
        return len(kwargs["observations"])

    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.project_spatial_observations",
        project,
    )
    observed_at = datetime.now(timezone.utc)
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=8,
        observations=[
            {
                "entity_id": str(fixture_id),
                "frame_entity_id": str(root_id),
                "observer_entity_id": str(role_id),
                "position_m": [1.0, 2.0, 3.0],
                "observed_at": observed_at,
                "confidence": 0.9,
            }
        ],
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        executed_by=uuid.uuid4(),
        created_at=observed_at,
    )
    scope = world_snapshot_entity_ids(snapshot)

    assert (
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=snapshot,
            allowed_entities=scope,
            allowed_frames=scope,
        )
        == 1
    )
    assert captured[0].entity_id == fixture_id
    assert captured[0].frame_entity_id == root_id
    assert captured[0].source_locator == {
        "kind": "external_task_observation",
        "operation_run_id": status.task_id,
        "effect_index": 7,
        "observer_entity_id": str(role_id),
    }
    first_locator = captured[0].source_locator
    assert (
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=snapshot,
            allowed_entities=scope,
            allowed_frames=scope,
        )
        == 1
    )
    assert captured[1].source_locator == first_locator


def test_observation_rejects_observer_outside_snapshot_scope(monkeypatch) -> None:
    root_id = uuid.uuid4()
    fixture_id = uuid.uuid4()
    observed_at = datetime.now(timezone.utc)
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=1,
        observations=[
            {
                "entity_id": str(fixture_id),
                "frame_entity_id": str(root_id),
                "observer_entity_id": str(uuid.uuid4()),
                "position_m": [1.0, 2.0, 3.0],
                "observed_at": observed_at,
            }
        ],
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        executed_by=uuid.uuid4(),
        created_at=observed_at,
    )
    scope = {root_id, fixture_id}

    with pytest.raises(OperationValidationError, match="observer outside the task"):
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=_snapshot(str(root_id), str(fixture_id)),
            allowed_entities=scope,
            allowed_frames=scope,
        )


def test_observation_without_sensor_identity_keeps_effect_locator(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    observed_at = datetime.now(timezone.utc)
    captured: list = []

    def project(_session, **kwargs):
        captured.extend(kwargs["observations"])
        return len(kwargs["observations"])

    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.project_spatial_observations",
        project,
    )
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=1,
        observations=[
            {
                "entity_id": str(entity_id),
                "frame_entity_id": str(entity_id),
                "position_m": [0.0, 0.0, 0.0],
                "observed_at": observed_at,
            }
        ],
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        executed_by=uuid.uuid4(),
        created_at=observed_at,
    )

    assert (
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=_snapshot(str(entity_id)),
            allowed_entities={entity_id},
            allowed_frames={entity_id},
        )
        == 1
    )
    assert captured[0].source_locator == {
        "kind": "external_task_observation",
        "operation_run_id": status.task_id,
        "effect_index": 0,
    }


def test_observation_batch_rejects_cursor_before_first_observation() -> None:
    entity_id = uuid.uuid4()
    observed_at = datetime.now(timezone.utc)
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=0,
        observations=[
            {
                "entity_id": str(entity_id),
                "frame_entity_id": str(entity_id),
                "position_m": [0.0, 0.0, 0.0],
                "observed_at": observed_at,
            }
        ],
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        executed_by=uuid.uuid4(),
        created_at=observed_at,
    )

    with pytest.raises(OperationValidationError, match="cursor precedes"):
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=_snapshot(str(entity_id)),
            allowed_entities={entity_id},
            allowed_frames={entity_id},
        )


def test_ambiguous_observation_is_retained_without_projection(monkeypatch) -> None:
    root_id = uuid.uuid4()
    observer_id = uuid.uuid4()
    candidates = [uuid.uuid4(), uuid.uuid4()]
    observed_at = datetime.now(timezone.utc)
    retained: list = []
    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.persist_spatial_evidence",
        lambda _session, **kwargs: retained.append(kwargs["evidence"]),
    )
    project = MagicMock()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.project_spatial_observations",
        project,
    )
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=1,
        observations=[
            {
                "observation_kind": "ambiguous",
                "detection_id": "camera-track-17",
                "identity_candidates": [
                    {"entity_id": str(candidates[0]), "likelihood": 0.7},
                    {"entity_id": str(candidates[1]), "likelihood": 0.3},
                ],
                "frame_entity_id": str(root_id),
                "observer_entity_id": str(observer_id),
                "position_m": [1.0, 2.0, 3.0],
                "observed_at": observed_at,
            }
        ],
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        executed_by=uuid.uuid4(),
        created_at=observed_at,
    )
    scope = {root_id, observer_id, *candidates}

    assert (
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=_snapshot(*(str(entity_id) for entity_id in scope)),
            allowed_entities=scope,
            allowed_frames=scope,
        )
        == 1
    )
    project.assert_not_called()
    assert len(retained) == 1
    assert retained[0].resolved_entity_id is None
    assert retained[0].detection_id == "camera-track-17"
    assert [candidate.entity_id for candidate in retained[0].identity_candidates] == candidates
    with pytest.raises(OperationValidationError, match="entity outside the task"):
        _project_observations(
            MagicMock(),
            run=run,
            status=status,
            site_model_id=uuid.uuid4(),
            snapshot=_snapshot(str(root_id), str(observer_id), str(candidates[0])),
            allowed_entities=scope - {candidates[1]},
            allowed_frames=scope,
        )


def test_ambiguous_observation_rejects_duplicate_candidates() -> None:
    entity_id = uuid.uuid4()
    with pytest.raises(ValueError, match="repeat identity candidates"):
        ExternalTaskStatus(
            protocol_version="lodge.external-task.v1",
            task_id=str(uuid.uuid4()),
            status="running",
            cursor=1,
            observations=[
                {
                    "observation_kind": "ambiguous",
                    "detection_id": "duplicate-track",
                    "identity_candidates": [
                        {"entity_id": str(entity_id), "likelihood": 0.6},
                        {"entity_id": str(entity_id), "likelihood": 0.4},
                    ],
                    "frame_entity_id": str(uuid.uuid4()),
                    "position_m": [0.0, 0.0, 0.0],
                    "observed_at": datetime.now(timezone.utc),
                }
            ],
        )


def test_external_observation_parsing_preserves_finite_vectors() -> None:
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=2,
        observations=[
            {
                "observation_kind": "resolved",
                "entity_id": str(uuid.uuid4()),
                "frame_entity_id": str(uuid.uuid4()),
                "position_m": [1.0, 2.0, 3.0],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": datetime.now(timezone.utc),
            },
            {
                "observation_kind": "coverage",
                "frame_entity_id": str(uuid.uuid4()),
                "observer_entity_id": str(uuid.uuid4()),
                "origin_m": [4.0, 5.0, 6.0],
                "endpoint_m": [7.0, 8.0, 9.0],
                "terminal_kind": "occupied",
                "observed_at": datetime.now(timezone.utc),
            },
        ],
    )

    assert status.observations[0].position_m == (1.0, 2.0, 3.0)
    assert status.observations[0].orientation_quaternion_xyzw == (0.0, 0.0, 0.0, 1.0)
    assert status.observations[1].origin_m == (4.0, 5.0, 6.0)
    assert status.observations[1].endpoint_m == (7.0, 8.0, 9.0)
