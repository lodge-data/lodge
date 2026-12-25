"""Bounded finalization cleanup for large tabular materializations."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.ontology.provenance.properties import (
    delete_stale_tabular_property_provenance,
    value_fingerprint,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    delete_stale_contribution_rows,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)


def test_stale_provenance_and_contributions_checkpoint_every_page(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="shipment",
        identity_columns=["shipment_id"],
    )
    entity = source_entity(
        project,
        table_id=table.id,
        name="Shipment 1",
        entity_type="shipment",
        identity={"shipment_id": "1"},
    )
    db_session.add(entity)
    db_session.flush()
    old_run = _run(db_session, project, table.id, mapping.id)
    current_run = _run(db_session, project, table.id, mapping.id)
    stale_provenance = [
        _provenance(db_session, project, entity.id, mapping.id, old_run.id) for _ in range(2)
    ]
    current_provenance = _provenance(db_session, project, entity.id, mapping.id, current_run.id)
    stale_contributions = [
        _contribution(db_session, project, table.id, mapping.id, old_run.id, entity.id, str(i))
        for i in range(2)
    ]
    current_contribution = _contribution(
        db_session, project, table.id, mapping.id, current_run.id, entity.id, "current"
    )
    stale_provenance_ids = [row.id for row in stale_provenance]
    current_provenance_id = current_provenance.id
    stale_contribution_ids = [row.id for row in stale_contributions]
    current_contribution_id = current_contribution.id
    db_session.commit()

    with pytest.raises(RuntimeError, match="fenced checkpoint"):
        delete_stale_tabular_property_provenance(
            db_session,
            mapping_id=mapping.id,
            materialization_run_id=current_run.id,
            tenant_id=project.tenant_id,
            page_size=1,
        )
    db_session.rollback()
    with pytest.raises(RuntimeError, match="fenced phase checkpoint"):
        delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current_run,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            page_size=1,
        )
    db_session.rollback()

    provenance_checkpoints: list[None] = []
    provenance_progress: list[int | None] = []
    assert (
        delete_stale_tabular_property_provenance(
            db_session,
            mapping_id=mapping.id,
            materialization_run_id=current_run.id,
            tenant_id=project.tenant_id,
            page_size=1,
            checkpoint=lambda: provenance_checkpoints.append(None),
            progress_callback=lambda stage, count, total: provenance_progress.append(count),
        )
        == 2
    )
    assert provenance_progress == [0, 1, 2]
    contribution_checkpoints: list[None] = []
    assert (
        delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current_run,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            page_size=1,
            phase_checkpoint=lambda: contribution_checkpoints.append(None),
        )
        == 2
    )
    db_session.commit()

    assert len(provenance_checkpoints) == 2
    assert len(contribution_checkpoints) == 3  # Includes the retained candidate page.
    assert all(
        db_session.get(OntologyPropertyProvenance, row_id) is None
        for row_id in stale_provenance_ids
    )
    assert db_session.get(OntologyPropertyProvenance, current_provenance_id) is not None
    assert all(
        db_session.get(EntityTabularContribution, row_id) is None
        for row_id in stale_contribution_ids
    )
    assert db_session.get(EntityTabularContribution, current_contribution_id) is not None


def test_oversized_later_cleanup_category_cannot_partially_delete_current_rows(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="shipment",
        identity_columns=["shipment_id"],
    )
    predecessor_table, predecessor = source_mapping(
        db_session,
        project,
        entity_type="shipment",
        identity_columns=["shipment_id"],
    )
    entity = source_entity(
        project,
        table_id=table.id,
        name="Shipment 1",
        entity_type="shipment",
        identity={"shipment_id": "1"},
    )
    db_session.add(entity)
    db_session.flush()
    old_run = _run(db_session, project, table.id, mapping.id)
    current_run = _run(db_session, project, table.id, mapping.id)
    predecessor_run = _run(db_session, project, predecessor_table.id, predecessor.id)
    current_stale_provenance = _provenance(db_session, project, entity.id, mapping.id, old_run.id)
    current_stale_contribution = _contribution(
        db_session, project, table.id, mapping.id, old_run.id, entity.id, "current-stale"
    )
    for index in range(2):
        _provenance(db_session, project, entity.id, predecessor.id, predecessor_run.id)
        _contribution(
            db_session,
            project,
            predecessor_table.id,
            predecessor.id,
            predecessor_run.id,
            entity.id,
            f"predecessor-{index}",
        )
    current_stale_provenance_id = current_stale_provenance.id
    current_stale_contribution_id = current_stale_contribution.id
    db_session.commit()

    with pytest.raises(RuntimeError, match="fenced checkpoint"):
        delete_stale_tabular_property_provenance(
            db_session,
            mapping_id=mapping.id,
            materialization_run_id=current_run.id,
            predecessor_mapping_ids=[predecessor.id],
            tenant_id=project.tenant_id,
            page_size=1,
        )
    assert db_session.get(OntologyPropertyProvenance, current_stale_provenance_id) is not None
    db_session.rollback()

    with pytest.raises(RuntimeError, match="fenced phase checkpoint"):
        delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current_run,
            predecessor_mapping_ids=[predecessor.id],
            predecessor_relationship_mapping_ids=[],
            page_size=1,
        )
    assert db_session.get(EntityTabularContribution, current_stale_contribution_id) is not None


def _run(
    session: Session,
    project: Project,
    datatable_id,
    mapping_id,
) -> TabularOntologyMaterializationRun:
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable_id,
        mapping_id=mapping_id,
        schema_fingerprint="stage26",
        status="completed",
    )
    session.add(run)
    session.flush()
    return run


def _provenance(session, project, entity_id, mapping_id, run_id):
    row = OntologyPropertyProvenance(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity_id,
        property_name="status",
        value_fingerprint=value_fingerprint("active"),
        value_type="string",
        source_kind="datatable",
        source_id=project.id,
        mapping_id=mapping_id,
        materialization_run_id=run_id,
    )
    session.add(row)
    session.flush()
    return row


def _contribution(session, project, datatable_id, mapping_id, run_id, entity_id, row_key):
    row = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable_id,
        mapping_id=mapping_id,
        materialization_run_id=run_id,
        entity_id=entity_id,
        row_key=row_key,
    )
    session.add(row)
    session.flush()
    return row
