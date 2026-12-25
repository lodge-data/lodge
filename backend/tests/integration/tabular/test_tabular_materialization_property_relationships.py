"""Real-Postgres property evidence for direct and join relationships."""

from __future__ import annotations

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.scale_policy as scale_policy
from backend.core.ontology.provenance.properties import value_fingerprint
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _patch_rows,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _custom_mapping,
)


@pytest.mark.parametrize("join_form", [False, True], ids=["direct", "join"])
def test_property_mode_relationship_evidence_is_exact_and_bounded(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    join_form: bool,
) -> None:
    """Both relationship forms retain one exact property record per edge."""
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    _seed_entity_type(db_session, project, "account")
    _seed_entity_type(db_session, project, "contact")
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="contact_at_account",
            display_name="Contact at account",
            from_entity_type="contact",
            to_entity_type="account",
            cardinality="many_to_one",
            properties=[],
        )
    )
    db_session.commit()
    account_table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=2,
    )
    contact_columns = ["contact_id", "full_name"]
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts",
        columns=_columns(*contact_columns),
        pk_columns=["contact_id"],
        row_count=2,
    )
    join_table = None
    account_mapping = _custom_mapping(
        db_session,
        account_table,
        {
            "entity_type": "account",
            "identity_columns": ["account_id"],
            "name_column": "account_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(account_table),
        },
    )
    if join_form:
        join_table = _datatable(
            db_session,
            project,
            name="Contact account links",
            columns=_columns("contact_id", "account_id"),
            pk_columns=["contact_id", "account_id"],
            row_count=2,
        )
        relationship = {
            "relationship_type": "contact_at_account",
            "source_columns": ["contact_id"],
            "target_identity_columns": ["account_id"],
            "target_mapping_id": str(account_mapping.id),
            "join_table_id": str(join_table.id),
            "join_source_columns": ["contact_id"],
            "join_target_columns": ["account_id"],
        }
    else:
        relationship = {
            "relationship_type": "contact_at_account",
            "source_columns": ["account_id"],
            "target_identity_columns": ["account_id"],
            "target_mapping_id": str(account_mapping.id),
        }
        contact_columns.append("account_id")
        contact_table.columns = _columns(*contact_columns)
        db_session.add(contact_table)
        db_session.commit()
    contact_mapping = _custom_mapping(
        db_session,
        contact_table,
        {
            "entity_type": "contact",
            "identity_columns": ["contact_id"],
            "name_column": "full_name",
            "property_mappings": [{"property": "full_name", "column": "full_name"}],
            "relationship_mappings": [relationship],
            "property_provenance_mode": "property",
            "schema_fingerprint": schema_fingerprint(contact_table),
        },
    )
    rows = {
        account_table.id: [
            {"account_id": "acct-1", "account_name": "Acme"},
            {"account_id": "acct-2", "account_name": "Beta"},
        ],
        contact_table.id: [
            {"contact_id": "contact-1", "full_name": "Ada", "account_id": "acct-1"},
            {"contact_id": "contact-2", "full_name": "Grace", "account_id": "acct-2"},
        ],
    }
    if join_table is not None:
        rows[join_table.id] = [
            {"contact_id": "contact-1", "account_id": "acct-1"},
            {"contact_id": "contact-2", "account_id": "acct-2"},
        ]
    _patch_rows(monkeypatch, rows)
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert run.status == "completed"
    rows = list(
        db_session.scalars(
            select(OntologyPropertyProvenance).where(
                col(OntologyPropertyProvenance.mapping_id) == contact_mapping.id
            )
        ).all()
    )
    entity_rows = [row for row in rows if row.target_kind == "entity_property"]
    relationship_rows = [row for row in rows if row.target_kind == "relationship_property"]
    assert len(entity_rows) == 6
    assert len(relationship_rows) == 2
    assert {row.property_name for row in relationship_rows} == {"relationship_type"}
    assert {row.value_fingerprint for row in relationship_rows} == {
        value_fingerprint("contact_at_account")
    }
    assert all(row.relationship_id is not None for row in relationship_rows)
    assert all(set(row.source_locator) == {"row_key"} for row in relationship_rows)
    assert all(
        isinstance(row.source_locator["row_key"], str)
        and len(row.source_locator["row_key"]) == 64
        for row in relationship_rows
    )
    expected_source_columns = ("contact_id",) if join_form else ("account_id",)
    assert {tuple(row.source_columns) for row in relationship_rows} == {
        expected_source_columns
    }
    assert db_session.scalar(
        select(func.count()).select_from(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == contact_mapping.id,
            col(EntityTabularContribution.relationship_id).is_not(None),
        )
    ) == 2
