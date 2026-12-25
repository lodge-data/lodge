from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_context import (
    _resolve_world_snapshot,
    parse_world_snapshot_parameter,
    resolve_external_task_context,
)


def _scope() -> tuple[SimpleNamespace, SimpleNamespace]:
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=branch_id,
        executed_by=uuid.uuid4(),
        parameters={},
    )
    model = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=branch_id,
    )
    return run, model


@pytest.mark.parametrize("value", ["", "bad-name", "9snapshot", "a" * 65, 4])
def test_world_snapshot_parameter_requires_a_bounded_parameter_name(value: object) -> None:
    with pytest.raises(OperationValidationError, match="valid parameter name"):
        parse_world_snapshot_parameter({"world_snapshot_parameter": value})


def test_missing_snapshot_override_captures_a_fresh_verified_snapshot() -> None:
    run, model = _scope()
    captured = SimpleNamespace(id=uuid.uuid4())
    with (
        patch(
            "backend.modules.ontology.operations.external_task_context.capture_spatial_world_snapshot",
            return_value=captured,
        ) as capture,
        patch(
            "backend.modules.ontology.operations.external_task_context.verify_spatial_world_snapshot",
            return_value=True,
        ),
    ):
        assert (
            _resolve_world_snapshot(
                MagicMock(),
                run=run,
                model=model,
                config={"world_snapshot_parameter": "comparison_snapshot_id"},
            )
            is captured
        )

    capture.assert_called_once()


def test_external_task_context_returns_the_scoped_world_and_role_bindings() -> None:
    run, model = _scope()
    model.status = "ready"
    model.facility_entity_id = uuid.uuid4()
    root = SimpleNamespace(
        id=model.facility_entity_id,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        project_branch_id=run.project_branch_id,
    )
    role = SimpleNamespace(id=uuid.uuid4())
    snapshot = SimpleNamespace(snapshot={"entities": []})
    binding = {"position_m": [0, 0, 0]}
    session = MagicMock()
    session.get.side_effect = lambda row_type, _row_id: (
        model if row_type is SiteModelVersion else root if row_type is Entity else None
    )

    with (
        patch(
            "backend.modules.ontology.operations.external_task_context._resolve_world_snapshot",
            return_value=snapshot,
        ),
        patch(
            "backend.modules.ontology.operations.external_task_context._snapshot_binding",
            return_value=binding,
        ),
    ):
        assert resolve_external_task_context(
            session,
            run=run,
            entities=(role,),
            config={"site_model_id": str(model.id)},
        ) == (model, root, snapshot, {role.id: binding})


def test_pinned_snapshot_must_match_the_exact_operation_scope_and_model() -> None:
    run, model = _scope()
    snapshot_id = uuid.uuid4()
    run.parameters = {"comparison_snapshot_id": str(snapshot_id)}
    wrong_model_snapshot = SimpleNamespace(
        id=snapshot_id,
        site_model_id=uuid.uuid4(),
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        project_branch_id=run.project_branch_id,
    )
    session = MagicMock()
    session.get.return_value = wrong_model_snapshot

    with pytest.raises(OperationValidationError, match="world snapshot is unavailable"):
        _resolve_world_snapshot(
            session,
            run=run,
            model=model,
            config={"world_snapshot_parameter": "comparison_snapshot_id"},
        )

    session.get.assert_called_once_with(SpatialWorldSnapshot, snapshot_id)


def test_pinned_snapshot_parameter_must_be_a_uuid() -> None:
    run, model = _scope()
    run.parameters = {"comparison_snapshot_id": "not-a-snapshot-id"}

    with pytest.raises(OperationValidationError, match="must identify a world snapshot"):
        _resolve_world_snapshot(
            MagicMock(),
            run=run,
            model=model,
            config={"world_snapshot_parameter": "comparison_snapshot_id"},
        )


def test_pinned_snapshot_reuses_the_verified_immutable_row() -> None:
    run, model = _scope()
    snapshot_id = uuid.uuid4()
    run.parameters = {"comparison_snapshot_id": str(snapshot_id)}
    snapshot = SimpleNamespace(
        id=snapshot_id,
        site_model_id=model.id,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        project_branch_id=run.project_branch_id,
    )
    session = MagicMock()
    session.get.return_value = snapshot

    with patch(
        "backend.modules.ontology.operations.external_task_context.verify_spatial_world_snapshot",
        return_value=True,
    ) as verify:
        assert (
            _resolve_world_snapshot(
                session,
                run=run,
                model=model,
                config={"world_snapshot_parameter": "comparison_snapshot_id"},
            )
            is snapshot
        )

    verify.assert_called_once_with(snapshot)
