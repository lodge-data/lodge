from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskStatus
from backend.modules.ontology.operations.resource_task_external import _project_observations


def _snapshot(*entity_ids: uuid.UUID) -> SpatialWorldSnapshot:
    return SpatialWorldSnapshot(
        project_id=uuid.uuid4(),
        site_model_id=uuid.uuid4(),
        content_hash="a" * 64,
        snapshot={"entities": [{"id": str(entity_id)} for entity_id in entity_ids]},
        entity_count=len(entity_ids),
        relationship_count=0,
    )


def test_coverage_observation_is_retained_without_entity_projection(monkeypatch) -> None:
    root_id = uuid.uuid4()
    observer_id = uuid.uuid4()
    observed_at = datetime.now(timezone.utc)
    retained: list = []

    def retain_coverage(_session, **kwargs):
        retained.append(kwargs["evidence"])
        return SimpleNamespace(inserted=True)

    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external."
        "persist_spatial_coverage_evidence",
        retain_coverage,
    )
    project = MagicMock()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.project_spatial_observations",
        project,
    )
    emit_event = MagicMock()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task_external.emit_domain_event",
        emit_event,
    )
    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id=str(uuid.uuid4()),
        status="running",
        cursor=4,
        observations=[
            {
                "observation_kind": "coverage",
                "frame_entity_id": str(root_id),
                "observer_entity_id": str(observer_id),
                "origin_m": [0.0, 0.0, 0.5],
                "endpoint_m": [2.0, 0.0, 0.5],
                "terminal_kind": "clear",
                "observed_at": observed_at,
                "confidence": 0.91,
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
    scope = {root_id, observer_id}
    site_model_id = uuid.uuid4()
    session = MagicMock()

    assert (
        _project_observations(
            session,
            run=run,
            status=status,
            site_model_id=site_model_id,
            snapshot=_snapshot(*scope),
            allowed_entities=scope,
            allowed_frames=scope,
        )
        == 1
    )
    project.assert_not_called()
    emit_event.assert_called_once_with(
        session,
        verb="ontology.spatial.coverage_observed",
        actor_id=run.executed_by,
        asset_kind="ontology_operation",
        asset_id=run.id,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        payload={"site_model_id": str(site_model_id), "observation_count": 1},
    )
    assert len(retained) == 1
    assert retained[0].terminal_kind == "clear"
    assert retained[0].source_claim_key == "effect:3"
    assert retained[0].source_locator == {
        "kind": "external_task_coverage",
        "operation_run_id": status.task_id,
        "effect_index": 3,
        "observer_entity_id": str(observer_id),
    }


@pytest.mark.parametrize(
    ("endpoint", "message"),
    [([0.0, 0.0, 0.0], "above zero"), ([1001.0, 0.0, 0.0], "at most 1000")],
)
def test_coverage_observation_rejects_invalid_ray(endpoint, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        ExternalTaskStatus(
            protocol_version="lodge.external-task.v1",
            task_id=str(uuid.uuid4()),
            status="running",
            cursor=1,
            observations=[
                {
                    "observation_kind": "coverage",
                    "frame_entity_id": str(uuid.uuid4()),
                    "observer_entity_id": str(uuid.uuid4()),
                    "origin_m": [0.0, 0.0, 0.0],
                    "endpoint_m": endpoint,
                    "terminal_kind": "clear",
                    "observed_at": datetime.now(timezone.utc),
                }
            ],
        )
