"""Tests for contract-aware property provenance retention."""

from __future__ import annotations

from sqlmodel import Session

from backend.core.ontology.provenance.properties import (
    TARGET_ENTITY_PROPERTY,
    TARGET_RELATIONSHIP_PROPERTY,
    value_fingerprint,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.ontology.property_provenance.retention import (
    prune_tabular_property_provenance_for_compact_contracts,
    prune_tabular_property_provenance_for_disabled_contracts,
)
from backend.scripts.ontology.ontology_property_provenance_retention import (
    property_provenance_retention_report,
)


def test_prunes_tabular_entity_property_provenance_for_disabled_contracts(
    db_session: Session,
    project: Project,
) -> None:
    disabled_entity = _entity(db_session, project, entity_type="evidence_record")
    retained_entity = _entity(db_session, project, entity_type="organization")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    _contract(db_session, project, "organization", strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY)
    pruned_row = _provenance(db_session, project, disabled_entity, source_kind="datatable")
    retained_row = _provenance(db_session, project, retained_entity, source_kind="datatable")
    pruned_row_id = pruned_row.id
    retained_row_id = retained_row.id
    db_session.commit()

    result = prune_tabular_property_provenance_for_disabled_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 1
    assert result.rows_pruned == 1
    assert result.batches == 1
    assert db_session.get(OntologyPropertyProvenance, pruned_row_id) is None
    assert db_session.get(OntologyPropertyProvenance, retained_row_id) is not None


def test_prunes_tabular_entity_property_provenance_for_source_composite_contracts(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="source_fact")
    _contract(
        db_session,
        project,
        "source_fact",
        strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
        composite_key_config={
            "keys": [
                {
                    "name": "source_fact_identity",
                    "role": "entity_unique",
                    "source": {"kind": "tabular_mapping"},
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["_tabular", "identity", "row_id"]},
                    ],
                }
            ]
        },
    )
    row = _provenance(db_session, project, entity, source_kind="datatable")
    row_id = row.id
    db_session.commit()

    result = prune_tabular_property_provenance_for_compact_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 1
    assert result.rows_pruned == 1
    assert db_session.get(OntologyPropertyProvenance, row_id) is None


def test_preserves_deterministic_contract_without_source_composite_key(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="person")
    _contract(
        db_session,
        project,
        "person",
        strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    )
    row = _provenance(db_session, project, entity, source_kind="datatable")
    db_session.commit()

    result = prune_tabular_property_provenance_for_compact_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 0
    assert result.rows_pruned == 0
    assert db_session.get(OntologyPropertyProvenance, row.id) is not None


def test_preserves_document_and_relationship_property_provenance(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    document_row = _provenance(db_session, project, entity, source_kind="document")
    relationship_row = _provenance(
        db_session,
        project,
        entity,
        source_kind="datatable",
        target_kind=TARGET_RELATIONSHIP_PROPERTY,
    )
    db_session.commit()

    result = prune_tabular_property_provenance_for_disabled_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 0
    assert result.rows_pruned == 0
    assert result.batches == 0
    assert db_session.get(OntologyPropertyProvenance, document_row.id) is not None
    assert db_session.get(OntologyPropertyProvenance, relationship_row.id) is not None


def test_dry_run_counts_without_deleting_property_provenance(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    row = _provenance(db_session, project, entity, source_kind="datatable")
    db_session.commit()

    result = prune_tabular_property_provenance_for_disabled_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        dry_run=True,
    )
    db_session.commit()

    assert result.candidate_rows == 1
    assert result.rows_pruned == 0
    assert result.batches == 0
    assert result.dry_run is True
    assert db_session.get(OntologyPropertyProvenance, row.id) is not None


def test_uses_latest_enabled_contract_version(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(
        db_session,
        project,
        "evidence_record",
        strategy=RESOLUTION_STRATEGY_DISABLED,
        version=1,
    )
    _contract(
        db_session,
        project,
        "evidence_record",
        strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
        version=2,
    )
    row = _provenance(db_session, project, entity, source_kind="datatable")
    db_session.commit()

    result = prune_tabular_property_provenance_for_disabled_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 0
    assert result.rows_pruned == 0
    assert result.batches == 0
    assert db_session.get(OntologyPropertyProvenance, row.id) is not None


def test_can_limit_pruning_batches(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    first = _provenance(db_session, project, entity, source_kind="datatable")
    second = _provenance(db_session, project, entity, source_kind="datatable")
    first_id = first.id
    second_id = second.id
    db_session.commit()

    result = prune_tabular_property_provenance_for_disabled_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        batch_size=1,
        max_batches=1,
    )
    db_session.commit()

    remaining = [
        db_session.get(OntologyPropertyProvenance, first_id),
        db_session.get(OntologyPropertyProvenance, second_id),
    ]
    assert result.candidate_rows == 2
    assert result.rows_pruned == 1
    assert result.batches == 1
    assert sum(row is not None for row in remaining) == 1


def test_retention_script_apply_commits_each_limited_batch(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    first = _provenance(db_session, project, entity, source_kind="datatable")
    second = _provenance(db_session, project, entity, source_kind="datatable")
    first_id = first.id
    second_id = second.id
    db_session.commit()

    payload = property_provenance_retention_report(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        apply=True,
        batch_size=1,
        max_batches=1,
    )

    remaining = [
        db_session.get(OntologyPropertyProvenance, first_id),
        db_session.get(OntologyPropertyProvenance, second_id),
    ]
    assert payload["result"] == {
        "candidate_rows": 2,
        "rows_pruned": 1,
        "batches": 1,
        "dry_run": False,
    }
    assert sum(row is not None for row in remaining) == 1


def _entity(db_session: Session, project: Project, *, entity_type: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=f"{entity_type} entity",
        aliases=[entity_type],
        properties={},
        source_documents=[],
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _contract(
    db_session: Session,
    project: Project,
    entity_type: str,
    *,
    strategy: str,
    version: int = 1,
    composite_key_config: dict | None = None,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=version,
        enabled=True,
        strategy=strategy,
        composite_key_config=composite_key_config or {},
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
    )
    db_session.add(contract)
    db_session.flush()
    return contract


def _provenance(
    db_session: Session,
    project: Project,
    entity: Entity,
    *,
    source_kind: str,
    target_kind: str = TARGET_ENTITY_PROPERTY,
) -> OntologyPropertyProvenance:
    row = OntologyPropertyProvenance(
        tenant_id=project.tenant_id,
        project_id=project.id,
        target_kind=target_kind,
        entity_id=entity.id,
        property_name="region",
        value_fingerprint=value_fingerprint("NA"),
        value_type="string",
        source_kind=source_kind,
        source_id=project.id,
        source_locator={"row_key": "1"},
        source_columns=["region"],
        identity_values={"id": "1"},
        emitter={"kind": "test"},
        status="active",
    )
    db_session.add(row)
    db_session.flush()
    return row
