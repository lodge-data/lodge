from __future__ import annotations

import uuid
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from backend.modules.asset_locators import LocatorValidationError
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    AssetSelection,
    ProjectionContractError,
    ProjectionEnvelope,
)
from backend.modules.ontology.relationship_contributions.service import (
    relationship_contribution_values,
    upsert_relationship_contribution,
)


@dataclass(frozen=True)
class _RelationshipRef:
    id: uuid.UUID
    project_id: uuid.UUID
    relationship_type: str


def test_relationship_contribution_values_validate_evidence_locator_by_default() -> None:
    project_id = uuid.uuid4()
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="authored",
    )
    envelope = _projection_envelope(project_id)

    with pytest.raises(LocatorValidationError):
        relationship_contribution_values(
            project_id=project_id,
            relationship=relationship,
            contribution_key="row-1",
            relationship_type="authored",
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_properties=None,
            evidence_locator={"unknown": "bad"},
            evidence_summary=None,
            projection_envelope=envelope,
        )


def test_relationship_contribution_values_accept_prevalidated_tabular_locator() -> None:
    project_id = uuid.uuid4()
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="authored",
    )
    envelope = _projection_envelope(project_id)
    locator = {"row_key": "row-1", "columns": ["author_id"]}

    values = relationship_contribution_values(
        project_id=project_id,
        relationship=relationship,
        contribution_key="row-1",
        relationship_type="authored",
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_properties=None,
        evidence_locator=locator,
        evidence_locator_validated=True,
        evidence_summary=None,
        projection_envelope=envelope,
    )

    assert values["evidence_locator"] == locator
    assert values["relationship_id"] == relationship.id
    assert values["output_locator"] is None


def test_relationship_contribution_values_validate_source_locator_override() -> None:
    project_id = uuid.uuid4()
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="mentions",
    )
    envelope = _projection_envelope(
        project_id,
        source_locator={"row_key": "source-row", "columns": ["source"]},
    )
    source_locator = {"row_key": "fact-row-1", "columns": ["from", "to"]}

    values = relationship_contribution_values(
        project_id=project_id,
        relationship=relationship,
        contribution_key="fact-row-1",
        relationship_type="mentions",
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_properties=None,
        source_locator=source_locator,
        evidence_locator={"row_key": "fact-row-1", "columns": ["from", "to"]},
        evidence_locator_validated=True,
        evidence_summary=None,
        projection_envelope=envelope,
    )

    assert values["source_locator"] == source_locator


def test_relationship_contribution_values_reject_invalid_source_locator_override() -> None:
    project_id = uuid.uuid4()
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="mentions",
    )
    envelope = _projection_envelope(project_id)

    with pytest.raises(LocatorValidationError):
        relationship_contribution_values(
            project_id=project_id,
            relationship=relationship,
            contribution_key="fact-row-1",
            relationship_type="mentions",
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_properties=None,
            source_locator={"unknown": "bad"},
            evidence_locator=None,
            evidence_summary=None,
            projection_envelope=envelope,
        )


def test_prevalidated_relationship_source_locator_is_datatable_only() -> None:
    project_id = uuid.uuid4()
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="mentions",
    )
    envelope = _projection_envelope(project_id, asset_kind=AssetKind.DOCUMENT)

    with pytest.raises(ProjectionContractError):
        relationship_contribution_values(
            project_id=project_id,
            relationship=relationship,
            contribution_key="fact-row-1",
            relationship_type="mentions",
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_properties=None,
            source_locator={"row_key": "fact-row-1"},
            source_locator_validated=True,
            evidence_locator=None,
            evidence_summary=None,
            projection_envelope=envelope,
        )


def test_prevalidated_relationship_evidence_locator_is_datatable_only() -> None:
    project_id = uuid.uuid4()
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="mentions",
    )
    envelope = _projection_envelope(project_id, asset_kind=AssetKind.DOCUMENT)

    with pytest.raises(ProjectionContractError):
        relationship_contribution_values(
            project_id=project_id,
            relationship=relationship,
            contribution_key="row-1",
            relationship_type="mentions",
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_properties=None,
            evidence_locator={"chunk_id": str(uuid.uuid4())},
            evidence_locator_validated=True,
            evidence_summary=None,
            projection_envelope=envelope,
        )


def test_repeated_contribution_key_coalesces_pending_update() -> None:
    project_id = uuid.uuid4()
    contribution_id = uuid.uuid4()
    envelope = _projection_envelope(project_id)
    relationship = _RelationshipRef(
        id=uuid.uuid4(),
        project_id=project_id,
        relationship_type="related_to",
    )
    pending: list[dict] = []
    pending_index: dict[uuid.UUID, int] = {}
    for evidence in ("first", "second"):
        upsert_relationship_contribution(
            SimpleNamespace(),
            project_id=project_id,
            relationship=relationship,
            contribution_key="same-key",
            relationship_type="related_to",
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            evidence_summary=evidence,
            projection_envelope=envelope,
            existing_contribution_ids_by_key={"same-key": contribution_id},
            pending_existing_updates=pending,
            pending_existing_update_index=pending_index,
            skip_existing_lookup=True,
            flush=False,
        )

    assert len(pending) == 1
    assert pending[0]["id"] == contribution_id
    assert pending[0]["evidence_summary"] == "second"


def _projection_envelope(
    project_id: uuid.UUID,
    *,
    asset_kind: AssetKind = AssetKind.DATATABLE,
    source_locator: dict[str, object] | None = None,
) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=None,
        source=AssetSelection(
            asset_kind=asset_kind,
            asset_id=uuid.uuid4(),
            locator=source_locator,
        ),
        projector_id="test",
        write_scope="test",
    )
