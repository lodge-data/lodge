"""Tests for the commit-capable ontology resolution recompile script."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityIdentifierClaim,
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.scripts.ontology.ontology_resolution_recompile import recompile_project_resolution


def test_recompile_project_resolution_can_activate_generated_revision(
    db_session: Session,
    project: Project,
) -> None:
    namespace = db_session.exec(
        select(IdentityNamespace).where(
            col(IdentityNamespace.tenant_id) == project.tenant_id,
            col(IdentityNamespace.name) == "doi",
        )
    ).one_or_none()
    if namespace is None:
        namespace = IdentityNamespace(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            name="doi",
            display_name="DOI",
            value_kind="string",
        )
        db_session.add(namespace)
    first = _entity(db_session, project, name="Semaglutide trial")
    second = _entity(db_session, project, name="Semaglutide trial duplicate")
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True, "source_definition_required": False},
    )
    db_session.add(contract)
    db_session.flush()
    for entity in (first, second):
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="publication",
                namespace_id=namespace.id,
                namespace_name="doi",
                raw_value="10.1000/example",
                normalized_value="10.1000/example",
                validation_status="valid",
            )
        )
    db_session.commit()

    payload = recompile_project_resolution(
        db_session,
        project_id=project.id,
        entity_types=["publication"],
        max_entity_types=None,
        apply_auto_merge=True,
        activate_revisions=True,
        sync_source_defined_contracts=False,
    )

    assert not payload["failures"], payload["failures"]
    assert payload["status"] == "completed"
    row = payload["entity_types"][0]
    assert row["entity_type"] == "publication"
    assert row["counts"]["auto_merge"] == 1
    assert row["counts"]["graph_changing_decisions"] == 1
    assert row["graph_revision_id"] is not None
    assert row["activated_revision_id"] == row["graph_revision_id"]
    db_session.refresh(project)
    assert str(project.active_entity_graph_revision_id) == row["activated_revision_id"]


def test_recompile_project_resolution_refreshes_stale_noop_revision(
    db_session: Session,
    project: Project,
) -> None:
    _entity(db_session, project, name="Current publication")
    _entity(db_session, project, name="New publication")
    stale_revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="baseline",
        metadata_json={
            "membership_mode": "canonical_overrides",
            "membership_count": 1,
        },
    )
    project.active_entity_graph_revision_id = stale_revision.id
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True, "source_definition_required": False},
    )
    db_session.add_all([stale_revision, project, contract])
    db_session.commit()

    payload = recompile_project_resolution(
        db_session,
        project_id=project.id,
        entity_types=["publication"],
        max_entity_types=None,
        apply_auto_merge=True,
        activate_revisions=True,
        sync_source_defined_contracts=False,
        sync_default_contracts=False,
    )

    assert not payload["failures"], payload["failures"]
    assert payload["status"] == "completed"
    row = payload["entity_types"][0]
    assert row["counts"]["graph_changing_decisions"] == 0
    assert row["graph_revision_id"] is not None
    assert row["activated_revision_id"] == row["graph_revision_id"]
    db_session.refresh(project)
    assert str(project.active_entity_graph_revision_id) == row["activated_revision_id"]


def test_recompile_project_resolution_persists_source_composite_key_repair(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Regulatory source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "application_number", "type": "TEXT"},
            {"name": "document_key", "type": "TEXT"},
        ],
        row_count=0,
        source_filename="regulatory.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Regulatory mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "regulatory_submission",
            "identity_columns": ["application_number"],
            "name_column": None,
            "property_mappings": [{"property": "document_key", "column": "document_key"}],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {"composite_from_identity_columns": True},
        },
    )
    db_session.add_all([table, mapping])
    db_session.commit()

    payload = recompile_project_resolution(
        db_session,
        project_id=project.id,
        entity_types=["regulatory_submission"],
        max_entity_types=0,
        apply_auto_merge=True,
        activate_revisions=False,
        sync_source_defined_contracts=True,
        source_composite_key_disambiguators=[f"{mapping.id}:document_key"],
    )

    assert payload["status"] == "completed"
    assert payload["options"]["source_composite_key_repairs"] == 1
    assert payload["source_composite_key_repairs"][0]["added_property_paths"] == [["document_key"]]
    contract = db_session.exec(
        select(EntityResolutionContract).where(
            col(EntityResolutionContract.entity_type_name) == "regulatory_submission"
        )
    ).one()
    assert contract.composite_key_config["keys"][0]["components"][-1] == {
        "kind": "property",
        "path": ["document_key"],
    }


def _entity(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str = "publication",
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity
