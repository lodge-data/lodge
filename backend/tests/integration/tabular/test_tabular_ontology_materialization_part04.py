"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.modules.ontology.tabular_mapping.materialization.cleanup as cleanup_module
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_relationship_materialization_uses_existing_target_contributions(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account", "contact"],
        relationship_types=[("contact_at_account", "contact", "account")],
    )
    account_table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=1,
    )
    account_mapping = _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    contact_mapping = _mapping(
        db_session,
        contact_table,
        entity_type="contact",
        identity_columns=["contact_id"],
        name_column="full_name",
        relationship_mappings=[
            {
                "relationship_type": "contact_at_account",
                "source_columns": ["account_id"],
                "target_mapping_id": str(account_mapping.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            contact_table.id: [
                {"contact_id": "contact-1", "account_id": "acct-1", "full_name": "Ada"}
            ],
        },
    )

    account_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    contact_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert account_run.status == "completed"
    assert contact_run.status == "completed"
    assert rerun.status == "completed"
    relationships = list(
        db_session.scalars(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).all()
    )
    assert len(relationships) == 1
    assert relationships[0].relationship_type == "contact_at_account"
    relationship_contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == contact_mapping.id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
        ).all()
    )
    assert len(relationship_contributions) == 1
    assert relationship_contributions[0].projector_id == tabular_relationship_projector_id(
        contact_mapping.id
    )
    assert relationship_contributions[0].write_scope == tabular_relationship_write_scope(
        contact_mapping.id
    )
    shared_contributions = list(
        db_session.scalars(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.relationship_id) == relationships[0].id
            )
        ).all()
    )
    assert len(shared_contributions) == 1
    assert (
        shared_contributions[0].contribution_key == relationship_contributions[0].relationship_key
    )
    assert shared_contributions[0].projector_id == tabular_relationship_projector_id(
        contact_mapping.id
    )
    assert shared_contributions[0].write_scope == tabular_relationship_write_scope(
        contact_mapping.id
    )
    assert shared_contributions[0].relationship_type == "contact_at_account"
    assert shared_contributions[0].from_entity_id == relationships[0].from_entity_id
    assert shared_contributions[0].to_entity_id == relationships[0].to_entity_id
    assert shared_contributions[0].source_asset_kind == "datatable"
    assert shared_contributions[0].output_locator is None
    assert relationships[0].projector_id == tabular_relationship_projector_id(contact_mapping.id)
    assert relationships[0].write_scope == tabular_relationship_write_scope(contact_mapping.id)
    assert relationships[0].properties["_tabular"]["projector_key"] == (
        TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY
    )
    relationship_provenance = list(
        db_session.scalars(
            select(OntologyPropertyProvenance).where(
                col(OntologyPropertyProvenance.relationship_id) == relationships[0].id
            )
        ).all()
    )
    assert len(relationship_provenance) == 1
    assert relationship_provenance[0].property_name == "relationship_type"
    assert relationship_provenance[0].projector_id == tabular_relationship_projector_id(
        contact_mapping.id
    )
    assert relationship_provenance[0].source_columns == ["account_id"]
    assert relationship_provenance[0].output_locator["relationship_property"] == (
        "relationship_type"
    )


def test_materialization_allows_blank_identity_values_when_mapping_opts_in(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["authorship"],
    )
    table = _datatable(
        db_session,
        project,
        name="Authorships",
        columns=_columns("work_id", "author_id", "institution_id", "author_name"),
        pk_columns=["work_id", "author_id", "institution_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="authorship",
        identity_columns=["work_id", "author_id", "institution_id"],
        name_column="author_name",
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "allow_blank_identity_values": True,
    }
    db_session.add(mapping)
    db_session.commit()
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "work_id": "W1",
                    "author_id": "A1",
                    "institution_id": "",
                    "author_name": "No Affiliation",
                }
            ]
        },
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.entity_count == 1
    contribution = db_session.scalar(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == mapping.id
        )
    )
    assert contribution is not None
    assert contribution.identity_values["institution_id"] == ""


def test_first_materialization_skips_stale_cleanup_without_prior_tabular_rows(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Fresh Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
        },
    )

    def fail_if_heavy_cleanup_runs(*args: object, **kwargs: object) -> None:
        raise AssertionError("fresh datatable materialization should skip stale cleanup")

    monkeypatch.setattr(
        cleanup_module,
        "archive_stale_type_mismatched_entities",
        fail_if_heavy_cleanup_runs,
    )
    monkeypatch.setattr(
        cleanup_module,
        "delete_stale_relationship_outputs",
        fail_if_heavy_cleanup_runs,
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.entity_count == 1


def test_same_mapping_rerun_skips_predecessor_orphan_scan(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Stable Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"account_id": "acct-1", "account_name": "Acme"}]},
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    def fail_if_predecessor_scan_runs(*args: object, **kwargs: object) -> None:
        raise AssertionError("same-mapping reruns have no predecessor orphans to scan")

    monkeypatch.setattr(
        cleanup_module,
        "_archive_stale_orphan_entities",
        fail_if_predecessor_scan_runs,
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert rerun.status == "completed"
    assert rerun.entity_count == 1


def test_relationship_stale_cleanup_is_projector_scope_bounded(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account", "contact", "lead"],
        relationship_types=[
            ("contact_at_account", "contact", "account"),
            ("lead_at_account", "lead", "account"),
        ],
    )
    account_table = _datatable(
        db_session,
        project,
        name="Scoped Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    people_table = _datatable(
        db_session,
        project,
        name="Scoped People",
        columns=_columns(
            "contact_id",
            "lead_id",
            "account_id",
            "alt_account_id",
            "full_name",
            "lead_name",
        ),
        pk_columns=["contact_id"],
        row_count=1,
    )
    account_mapping = _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    contact_mapping = _mapping(
        db_session,
        people_table,
        entity_type="contact",
        identity_columns=["contact_id"],
        name_column="full_name",
        relationship_mappings=[
            {
                "relationship_type": "contact_at_account",
                "source_columns": ["account_id"],
                "target_mapping_id": str(account_mapping.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
        version=1,
    )
    lead_mapping = _mapping(
        db_session,
        people_table,
        entity_type="lead",
        identity_columns=["lead_id"],
        name_column="lead_name",
        relationship_mappings=[
            {
                "relationship_type": "lead_at_account",
                "source_columns": ["alt_account_id"],
                "target_mapping_id": str(account_mapping.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
        version=2,
    )
    initial_people_rows = [
        {
            "contact_id": "contact-1",
            "lead_id": "lead-1",
            "account_id": "acct-1",
            "alt_account_id": "acct-1",
            "full_name": "Ada",
            "lead_name": "Ada Lead",
        }
    ]
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            people_table.id: initial_people_rows,
        },
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=people_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=lead_mapping,
        datatable=people_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.flush()
    assert {
        row.relationship_type
        for row in db_session.scalars(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).all()
    } == {"contact_at_account", "lead_at_account"}

    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            people_table.id: [
                {
                    **initial_people_rows[0],
                    "account_id": "",
                    "alt_account_id": "acct-1",
                }
            ],
        },
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=people_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert rerun.status == "completed"
    relationships = list(
        db_session.scalars(
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project.id)
            .order_by(col(EntityRelationship.relationship_type).asc())
        ).all()
    )
    assert [row.relationship_type for row in relationships] == ["lead_at_account"]
    relationship_contributions = list(
        db_session.scalars(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.project_id) == project.id
            )
        ).all()
    )
    assert len(relationship_contributions) == 1
    assert relationship_contributions[0].projector_id == tabular_relationship_projector_id(
        lead_mapping.id
    )
