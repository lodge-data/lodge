from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.site_models import SpatialObservationEvidence
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_observation_requirements import (
    audit_observation_requirements,
    bind_observation_requirements,
    enforce_observation_requirements,
    parse_observation_requirements,
)


def _config(**requirement) -> dict:
    return {
        "roles": [{"name": "subject"}, {"name": "sensor"}],
        "observation_requirements": [{"observed_role": "subject", **requirement}],
    }


@pytest.mark.parametrize(
    ("requirement", "message"),
    [
        ({"observed_role": "missing"}, "configured role"),
        ({"unknown": True}, "unsupported fields"),
        ({"minimum_observations_per_entity": 0}, "integer from 1"),
        ({"minimum_distinct_observers": True}, "integer from 0"),
        ({"allow_ambiguous_identity": "yes"}, "must be boolean"),
    ],
)
def test_observation_requirement_configuration_fails_closed(
    requirement: dict, message: str
) -> None:
    config = _config(**requirement)
    if requirement.get("observed_role") == "missing":
        config["observation_requirements"] = [requirement]

    with pytest.raises(OperationValidationError, match=message):
        parse_observation_requirements(config)


def test_observation_requirements_bind_roles_and_audit_retained_evidence() -> None:
    subject = SimpleNamespace(id=uuid.uuid4())
    sensor_one = SimpleNamespace(id=uuid.uuid4())
    sensor_two = SimpleNamespace(id=uuid.uuid4())
    config = _config(
        observer_role="sensor",
        minimum_observations_per_entity=2,
        minimum_distinct_observers=2,
        allow_ambiguous_identity=True,
    )
    bound = bind_observation_requirements(
        config,
        {"subject": (subject,), "sensor": (sensor_one, sensor_two)},
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_branch_id=uuid.uuid4(),
    )
    rows = [
        SpatialObservationEvidence(
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            project_branch_id=run.project_branch_id,
            site_model_id=uuid.uuid4(),
            source_operation_run_id=run.id,
            frame_entity_id=uuid.uuid4(),
            observer_entity_id=sensor_one.id,
            resolved_entity_id=subject.id,
            resolution_status="resolved",
            identity_candidates=[],
            x_m=0,
            y_m=0,
            z_m=0,
            qx=0,
            qy=0,
            qz=0,
            qw=1,
            observed_at=datetime.now(timezone.utc),
            claim_fingerprint="a" * 64,
            payload_hash="b" * 64,
            source_locator={},
        ),
        SpatialObservationEvidence(
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            project_branch_id=run.project_branch_id,
            site_model_id=uuid.uuid4(),
            source_operation_run_id=run.id,
            frame_entity_id=uuid.uuid4(),
            observer_entity_id=sensor_two.id,
            resolved_entity_id=None,
            detection_id="track-1",
            resolution_status="ambiguous",
            identity_candidates=[
                {"entity_id": str(subject.id), "likelihood": 0.7},
                {"entity_id": str(uuid.uuid4()), "likelihood": 0.3},
            ],
            x_m=0,
            y_m=0,
            z_m=0,
            qx=0,
            qy=0,
            qz=0,
            qw=1,
            observed_at=datetime.now(timezone.utc),
            claim_fingerprint="c" * 64,
            payload_hash="d" * 64,
            source_locator={},
        ),
    ]
    session = MagicMock()
    session.exec.return_value.all.return_value = rows

    audits = audit_observation_requirements(
        session,
        run=run,
        bound_requirements=bound,
    )

    assert audits[0]["satisfied"] is True
    assert audits[0]["entities"] == [
        {
            "entity_id": str(subject.id),
            "observation_count": 2,
            "distinct_observer_entity_ids": sorted([str(sensor_one.id), str(sensor_two.id)]),
            "satisfied": True,
        }
    ]
    enforce_observation_requirements(audits)


def test_observation_requirements_reject_external_success_without_evidence() -> None:
    subject = SimpleNamespace(id=uuid.uuid4())
    bound = bind_observation_requirements(
        _config(),
        {"subject": (subject,), "sensor": ()},
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_branch_id=None,
    )
    session = MagicMock()
    session.exec.return_value.all.return_value = []

    audits = audit_observation_requirements(
        session,
        run=run,
        bound_requirements=bound,
    )

    assert audits[0]["entities"][0]["observation_count"] == 0
    assert audits[0]["satisfied"] is False
    with pytest.raises(OperationValidationError, match="without satisfying"):
        enforce_observation_requirements(audits)
