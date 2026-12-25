"""Prior-output discovery stays within the table's project in both storage paths."""

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.existing_state import (
    load_existing_materialization_state,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


@pytest.mark.parametrize("legacy", [False, True])
def test_prior_output_discovery_scopes_actual_materialization_lookup(
    db_session: Session, project: Project, legacy: bool
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="publication", identity_columns=["id"]
    )
    other = Project(
        name="Other history project", owner_id=project.owner_id, tenant_id=project.tenant_id
    )
    db_session.add(other)
    db_session.flush()
    entity = Entity(
        project_id=other.id,
        tenant_id=project.tenant_id,
        entity_type="publication",
        canonical_name="Prior output",
        properties={"_tabular": {"datatable_id": str(table.id)}} if legacy else {},
    )
    db_session.add(entity)
    db_session.flush()
    contribution = None
    if not legacy:
        run = TabularOntologyMaterializationRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="test-schema",
            status="completed",
        )
        db_session.add(run)
        db_session.flush()
        contribution = EntityTabularContribution(
            project_id=other.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key=uuid.uuid4().hex,
        )
        db_session.add(contribution)
        db_session.flush()

    def discover() -> bool:
        state = load_existing_materialization_state(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            validation=MappingValidation(
                entity_type="publication",
                identity_columns=["id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[],
            ),
            rows=RowSource.from_list([]),
            relationship_projection_enabled=False,
            resolved_relationship_mappings=[],
            stage_timings_sec={},
            skip_legacy_output_hydration=True,
        )
        return state.datatable_had_prior_tabular_contributions

    assert not discover()
    entity.project_id = project.id
    db_session.add(entity)
    if contribution is not None:
        contribution.project_id = project.id
        db_session.add(contribution)
    db_session.flush()
    assert discover()
