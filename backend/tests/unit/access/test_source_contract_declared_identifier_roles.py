"""Identifier roles declared on a contract survive a tabular-mapping resync."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract

_ENTITY_TYPE = "customer"


def _roles(*pairs: tuple[str, str]) -> dict[str, Any]:
    return {"namespaces": [{"namespace": ns, "role": role} for ns, role in pairs]}


def _mapping(session: Session, project: Project, claims: list[dict[str, Any]] | None = None):
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"customers {uuid.uuid4().hex[:8]}",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "customer_number", "type": "TEXT"}, {"name": "mail", "type": "TEXT"}],
        row_count=0,
        source_filename="customers.csv",
    )
    session.add(table)
    session.commit()
    config: dict[str, Any] = {
        "entity_type": _ENTITY_TYPE,
        "identity_columns": ["customer_number"],
        "name_column": None,
        "property_mappings": [{"column": "mail", "property": "mail"}],
        "relationship_mappings": [],
        "aggregation": "row_per_entity",
    }
    if claims is not None:
        config["identity_resolution"] = {
            "identifier_claims": claims,
            "composite_from_identity_columns": True,
        }
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="customer mapping",
        schema_fingerprint="test-schema",
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _sync(session: Session, project: Project, mapping: TabularOntologyMapping):
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        session, mapping=mapping, tenant_id=project.tenant_id
    )
    session.commit()
    assert contract is not None
    return contract


def _declare(
    session: Session, project: Project, current: EntityResolutionContract, roles: dict[str, Any]
) -> EntityResolutionContract:
    """An operator or agent adds roles to the contract, as the admin update does."""

    declared = supersede_contract(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=_ENTITY_TYPE,
        current=current,
        identifier_role_config=roles,
    )
    session.commit()
    return declared


def _resync_after_edit(session: Session, project: Project, mapping: TabularOntologyMapping):
    mapping.mapping_config = {**mapping.mapping_config, "name_column": "customer_number"}
    session.add(mapping)
    session.commit()
    return _sync(session, project, mapping)


def test_declared_role_survives_a_mapping_resync_without_churning_versions(
    db_session: Session, project: Project
) -> None:
    mapping = _mapping(db_session, project)
    compiled = _sync(db_session, project, mapping)
    _declare(
        db_session,
        project,
        compiled,
        _roles(("email", "entity_unique"), ("phone", "entity_unique")),
    )

    resynced = _resync_after_edit(db_session, project, mapping)
    again = _sync(db_session, project, mapping)

    assert ir.entity_unique_identifier_namespaces(resynced) == {"email", "phone"}
    assert "shadowed_declared_identifier_roles" not in (resynced.metadata_json or {})
    # The resync that keeps the declaration is a no-op the next time round.
    assert again.id == resynced.id


def test_mapping_claim_with_another_role_wins_and_records_the_dropped_role(
    db_session: Session, project: Project
) -> None:
    mapping = _mapping(db_session, project)
    compiled = _sync(db_session, project, mapping)
    _declare(db_session, project, compiled, _roles(("email", "entity_unique")))
    mapping.mapping_config = {
        **mapping.mapping_config,
        "identity_resolution": {
            "identifier_claims": [{"column": "mail", "namespace": "email", "role": "weak_signal"}],
            "composite_from_identity_columns": True,
        },
    }
    db_session.add(mapping)
    db_session.commit()

    resynced = _sync(db_session, project, mapping)

    assert ir.entity_unique_identifier_namespaces(resynced) == set()
    assert ir.weak_signal_identifier_namespaces(resynced) == {"email"}
    assert resynced.metadata_json["shadowed_declared_identifier_roles"] == ["email"]


def test_role_a_mapping_stops_claiming_is_dropped(db_session: Session, project: Project) -> None:
    mapping = _mapping(
        db_session,
        project,
        claims=[{"column": "mail", "namespace": "email", "role": "entity_unique"}],
    )
    claimed = _sync(db_session, project, mapping)
    assert ir.entity_unique_identifier_namespaces(claimed) == {"email"}
    mapping.mapping_config = {
        key: value for key, value in mapping.mapping_config.items() if key != "identity_resolution"
    }
    db_session.add(mapping)
    db_session.commit()

    resynced = _sync(db_session, project, mapping)

    assert ir.entity_unique_identifier_namespaces(resynced) == set()
