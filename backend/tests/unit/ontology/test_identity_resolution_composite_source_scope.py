"""Coverage for source-scoped composite-key resolution."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def _source_mapping(
    session: Session,
    project: Project,
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="regulatory submission source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "application_number", "type": "TEXT"}],
        row_count=0,
        source_filename="regulatory_submission.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="regulatory submission mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "regulatory_submission",
            "identity_columns": ["application_number"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {
                "composite_from_identity_columns": True,
                "activation_gates": {"max_duplicate_block_size": 5},
            },
        },
    )
    session.add_all([table, mapping])
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def _source_entity(
    project: Project,
    *,
    table_id: uuid.UUID,
    name: str,
    mapping_id: uuid.UUID | None,
    extra_props: dict[str, Any] | None = None,
) -> Entity:
    tabular = {"identity": {"application_number": "BLA125469"}}
    if mapping_id is not None:
        tabular["mapping_id"] = str(mapping_id)
    # Non-_tabular properties drive the divergent-payload metric, so differing
    # extra_props across sources reproduce a "divergent" merge block.
    properties: dict[str, Any] = {"_tabular": tabular, **(extra_props or {})}
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name=name,
        aliases=[],
        properties=properties,
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )


def test_source_scope_allows_absent_mapping_id_but_excludes_different_mapping_id(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _source_mapping(db_session, project)
    matching = _source_entity(
        project,
        table_id=table.id,
        name="BLA125469 matching mapping",
        mapping_id=mapping.id,
    )
    missing = _source_entity(
        project,
        table_id=table.id,
        name="BLA125469 missing mapping metadata",
        mapping_id=None,
    )
    other_mapping = _source_entity(
        project,
        table_id=table.id,
        name="BLA125469 other mapping",
        mapping_id=uuid.uuid4(),
    )
    db_session.add_all([matching, missing, other_mapping])
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    assert contract is not None

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["graph_changing_decisions"] == 1
    assert len(result.candidates) == 1
    candidate_entity_ids = {
        result.candidates[0].source_entity_id,
        result.candidates[0].candidate_entity_id,
    }
    assert candidate_entity_ids == {matching.id, missing.id}
    assert other_mapping.id not in candidate_entity_ids


def _table(session: Session, project: Project) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"source {uuid.uuid4().hex[:8]}",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "application_number", "type": "TEXT"}],
        row_count=0,
        source_filename="regulatory_submission.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _mapping_with_scope(
    session: Session,
    project: Project,
    *,
    datatable: DataTable,
    scope: str,
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=f"{scope} mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "regulatory_submission",
            "identity_columns": ["application_number"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {
                "composite_from_identity_columns": True,
                "default_scope": scope,
                "activation_gates": {"max_duplicate_block_size": 5},
            },
        },
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def test_project_scope_merges_same_key_across_different_sources(
    db_session: Session,
    project: Project,
) -> None:
    # The same business key loaded from two different tables must collapse to one
    # entity when the identity is declared unique across the whole project — even
    # though each source carries different columns (a "divergent" merge block),
    # which is exactly what a cross-source dedup looks like.
    table_a = _table(db_session, project)
    table_b = _table(db_session, project)
    mapping = _mapping_with_scope(db_session, project, datatable=table_a, scope="project")
    from_a = _source_entity(
        project,
        table_id=table_a.id,
        name="BLA125469 from table A",
        mapping_id=mapping.id,
        extra_props={"reviewed": True},
    )
    from_b = _source_entity(
        project, table_id=table_b.id, name="BLA125469 from table B", mapping_id=None
    )
    db_session.add_all([from_a, from_b])
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    assert contract is not None
    assert contract.composite_key_config["keys"][0]["scope"] == "project"
    # Project scope must not cap the divergent-block count, or the merge below
    # would compute but never apply.
    assert "max_divergent_composite_key_blocks" not in contract.activation_gate_config

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 1
    # The divergent merge must actually apply, not just be computed.
    assert not result.run.counts.get("activation_gate_blocked")
    assert int(result.run.counts.get("graph_changing_decisions") or 0) == 1
    assert {
        result.candidates[0].source_entity_id,
        result.candidates[0].candidate_entity_id,
    } == {from_a.id, from_b.id}


def test_source_scope_does_not_merge_across_sources(
    db_session: Session,
    project: Project,
) -> None:
    # The default (source-asset) scope must stay per-table: identical keys in two
    # different tables remain distinct entities.
    table_a = _table(db_session, project)
    table_b = _table(db_session, project)
    mapping = _mapping_with_scope(db_session, project, datatable=table_a, scope="source_asset")
    from_a = _source_entity(
        project, table_id=table_a.id, name="BLA125469 from table A", mapping_id=mapping.id
    )
    from_b = _source_entity(
        project, table_id=table_b.id, name="BLA125469 from table B", mapping_id=None
    )
    db_session.add_all([from_a, from_b])
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    assert contract is not None
    assert contract.composite_key_config["keys"][0]["scope"] == "source_asset"
    # Source scope keeps the strict divergent-block cap.
    assert contract.activation_gate_config["max_divergent_composite_key_blocks"] == 0

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 0
