from __future__ import annotations

import uuid

import pytest

from backend.core.ontology.branch_scope import project_branch_scope
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    AssetSelection,
    ProjectionContractError,
    ProjectionEnvelope,
    projection_column_values,
)


def test_projection_envelope_rejects_a_main_write_inside_a_branch() -> None:
    envelope = ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        source=AssetSelection(asset_kind=AssetKind.DATATABLE, asset_id=uuid.uuid4()),
        projector_id="test",
        write_scope="test",
    )

    with project_branch_scope(uuid.uuid4()):
        with pytest.raises(ProjectionContractError, match="branch scope"):
            projection_column_values(envelope)
