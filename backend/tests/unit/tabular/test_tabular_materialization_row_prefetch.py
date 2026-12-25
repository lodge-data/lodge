from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _EntityEndpointRef,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionRef,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_state import (
    _load_reusable_archived_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    existing_entity_ids,
    existing_relationship_keys,
    prior_rows_for_window,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


def _validation() -> MappingValidation:
    return MappingValidation(
        entity_type="game",
        identity_columns=["game_id"],
        name_column="name",
        property_mappings=[],
        relationship_mappings=[],
    )


def test_window_prefetch_loads_only_prior_entities_and_direct_edges() -> None:
    datatable_id = uuid.uuid4()
    target_datatable_id = uuid.uuid4()
    original_source_id = uuid.uuid4()
    branch_source_id = uuid.uuid4()
    target_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    rows = [
        {"game_id": "G1", "team_id": "T1"},
        {"game_id": "G2", "team_id": "T1"},
    ]
    existing = {
        _row_key(datatable_id, {"game_id": "G1"}): ExistingContributionRef(
            row_key="G1",
            entity_id=original_source_id,
        )
    }
    target_mapping = TabularOntologyMapping.model_construct(
        id=uuid.uuid4(),
        datatable_id=target_datatable_id,
    )
    resolved = _ResolvedRelationshipMapping(
        relationship={
            "relationship_type": "played_at",
            "source_columns": ["team_id"],
            "target_identity_columns": ["team_id"],
        },
        target_mapping=target_mapping,
        target_entities_by_row_key={
            _row_key(target_datatable_id, {"team_id": "T1"}): _EntityEndpointRef(
                id=target_id,
                project_id=project_id,
                tenant_id=tenant_id,
            )
        },
    )
    branch_source = Entity(
        id=branch_source_id,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type="game",
        canonical_name="Game 1",
    )

    prior_rows = prior_rows_for_window(
        rows,
        datatable_id=datatable_id,
        validation=_validation(),
        existing=existing,
    )
    assert existing_entity_ids(prior_rows) == {original_source_id}
    assert existing_relationship_keys(
        prior_rows,
        existing_entities_by_id={original_source_id: branch_source},
        resolved_relationship_mappings=[resolved],
    ) == {(branch_source_id, target_id, "played_at")}


def test_archived_recovery_does_not_scan_when_no_candidate_exists(
    db_session: Session,
    project: Project,
) -> None:
    mapping = TabularOntologyMapping.model_construct(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
    )
    datatable = DataTable.model_construct(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    def unexpected_scan():
        raise AssertionError("source rows were scanned without an archived candidate")
        yield {}

    result = _load_reusable_archived_entities(
        db_session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=project.tenant_id,
        validation=_validation(),
        rows=RowSource(count=1_000_000, factory=unexpected_scan),
        excluded_row_keys=set(),
    )

    assert result == {}
