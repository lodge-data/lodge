"""Composite key audit short-circuit behavior."""

from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_metrics import (
    composite_key_coverage_stats,
)


def test_composite_key_coverage_stats_can_stop_after_clean_key(
    db_session: Session,
    project: Project,
) -> None:
    source_asset_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source Fact 1",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(mapping_id)},
                    "source_key": "unique-1",
                    "alternate_key": "alternate-1",
                },
                source_asset_id=source_asset_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source Fact 2",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(mapping_id)},
                    "source_key": "unique-2",
                    "alternate_key": "alternate-2",
                },
                source_asset_id=source_asset_id,
            ),
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "primary_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(mapping_id),
                        "datatable_id": str(source_asset_id),
                    },
                },
                {
                    "name": "alternate_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["alternate_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(mapping_id),
                        "datatable_id": str(source_asset_id),
                    },
                },
            ]
        },
    )
    db_session.add(contract)
    db_session.commit()

    exhaustive_stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="source_fact",
        contract=contract,
        entity_count=2,
    )
    short_circuit_stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="source_fact",
        contract=contract,
        entity_count=2,
        stop_after_clean_key=True,
    )

    assert list(exhaustive_stats) == ["primary_identity", "alternate_identity"]
    assert list(short_circuit_stats) == ["primary_identity"]
    assert short_circuit_stats["primary_identity"]["coverage_ratio"] == 1.0
    assert short_circuit_stats["primary_identity"]["candidate_pairs"] == 0


def test_identifier_composite_key_stats_count_duplicate_claim_rows_once(
    db_session: Session,
    project: Project,
) -> None:
    namespace = db_session.exec(
        select(IdentityNamespace).where(
            IdentityNamespace.tenant_id == project.tenant_id,
            IdentityNamespace.name == "doi",
        )
    ).one_or_none()
    if namespace is None:
        namespace = IdentityNamespace(tenant_id=project.tenant_id, name="doi", display_name="DOI")
        db_session.add(namespace)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Publication",
        aliases=[],
        properties={"source_key": "source-1"},
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="publication",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="10.1000/example",
                normalized_value="10.1000/example",
            ),
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="publication",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="https://doi.org/10.1000/example",
                normalized_value="10.1000/example",
            ),
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "doi_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "identifier", "namespace": namespace.name},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                },
            ]
        },
    )
    db_session.add(contract)
    db_session.commit()

    stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="publication",
        contract=contract,
        entity_count=1,
    )

    assert stats["doi_identity"]["entities_in_scope"] == 1
    assert stats["doi_identity"]["entities_with_complete_key"] == 1
    assert stats["doi_identity"]["distinct_key_values"] == 1
    assert stats["doi_identity"]["duplicate_blocks"] == 0
    assert stats["doi_identity"]["candidate_pairs"] == 0


def test_source_defined_composite_key_uses_materialized_source_identity_key(
    db_session: Session,
    project: Project,
) -> None:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Source facts",
        pg_table_name=f"data_{uuid.uuid4().hex}",
    )
    db_session.add(datatable)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        name="Source fact mapping",
        schema_fingerprint="abc123",
        mapping_config={
            "entity_type": "source_fact",
            "identity_columns": ["source_id", "line_number"],
        },
    )
    db_session.add(mapping)
    db_session.flush()
    for index in range(2):
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name=f"Fact {index}",
                aliases=[],
                properties={"_tabular": {"mapping_id": str(mapping.id)}},
                source_asset_kind="datatable",
                source_asset_id=datatable.id,
                source_mapping_id=mapping.id,
                source_identity_key=f"row-key-{index}",
            )
        )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "source_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {
                            "kind": "property",
                            "path": ["_tabular", "identity", "source_id"],
                        },
                        {
                            "kind": "property",
                            "path": ["_tabular", "identity", "line_number"],
                        },
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(mapping.id),
                        "datatable_id": str(datatable.id),
                    },
                },
            ]
        },
    )
    db_session.add(contract)
    db_session.commit()

    stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="source_fact",
        contract=contract,
        entity_count=2,
    )

    assert stats["source_identity"]["component_count"] == 3
    assert stats["source_identity"]["entities_in_scope"] == 2
    assert stats["source_identity"]["entities_with_complete_key"] == 2
    assert stats["source_identity"]["distinct_key_values"] == 2
    assert stats["source_identity"]["candidate_pairs"] == 0


def test_source_defined_composite_key_uses_source_identity_for_repaired_component_shape(
    db_session: Session,
    project: Project,
) -> None:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Recovered source facts",
        pg_table_name=f"data_{uuid.uuid4().hex}",
    )
    db_session.add(datatable)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        name="Recovered fact mapping",
        schema_fingerprint="abc123",
        mapping_config={
            "entity_type": "source_fact",
            "identity_columns": ["source_id", "__row_id"],
            "property_mappings": [{"column": "source_record_id", "property": "source_record_id"}],
        },
    )
    db_session.add(mapping)
    db_session.flush()
    for index in range(2):
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name=f"Recovered fact {index}",
                aliases=[],
                properties={
                    "_tabular": {
                        "mapping_id": str(mapping.id),
                        "identity": {"source_id": "same-source"},
                    },
                    "source_record_id": "legacy-disambiguator-collision",
                },
                source_asset_kind="datatable",
                source_asset_id=datatable.id,
                source_mapping_id=mapping.id,
                source_identity_key=f"current-row-key-{index}",
            )
        )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "source_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {
                            "kind": "property",
                            "path": ["_tabular", "identity", "source_id"],
                        },
                        {"kind": "property", "path": ["source_record_id"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(mapping.id),
                        "datatable_id": str(datatable.id),
                        "repair_kind": "source_defined_composite_key_disambiguator",
                    },
                },
            ]
        },
    )
    db_session.add(contract)
    db_session.commit()

    stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="source_fact",
        contract=contract,
        entity_count=2,
    )

    assert stats["source_identity"]["entities_in_scope"] == 2
    assert stats["source_identity"]["entities_with_complete_key"] == 2
    assert stats["source_identity"]["distinct_key_values"] == 2
    assert stats["source_identity"]["duplicate_blocks"] == 0
    assert stats["source_identity"]["candidate_pairs"] == 0
