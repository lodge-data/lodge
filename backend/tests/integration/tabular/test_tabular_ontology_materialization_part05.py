"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_relationship_predecessor_cleanup_runs_with_zero_current_rows(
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
        name="Zero Row Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Zero Row Contacts",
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
    first_contact_mapping = _mapping(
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
        version=1,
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
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=first_contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.flush()
    assert (
        db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).first()
        is not None
    )

    first_contact_mapping.status = "superseded"
    db_session.add(first_contact_mapping)
    db_session.commit()
    replacement_contact_mapping = _mapping(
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
        version=2,
    )
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            contact_table.id: [],
        },
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=replacement_contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert rerun.status == "completed"
    assert (
        db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).first()
        is None
    )
    assert (
        db_session.exec(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.projector_id)
                == tabular_relationship_projector_id(first_contact_mapping.id)
            )
        ).first()
        is None
    )
    assert (
        db_session.exec(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == first_contact_mapping.id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
        ).first()
        is None
    )


def test_materialization_fails_closed_on_structural_schema_drift(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    # The mapped name column is gone: a drift no re-pin may carry the mapping across.
    table.columns = _columns("account_id")
    db_session.add(table)
    db_session.commit()
    _patch_rows(
        monkeypatch,
        {table.id: [{"account_id": "acct-1"}]},
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "failed"
    # The drift is the run's failure, not a source row's.
    assert run.failed_row_count == 0
    assert "different DataTable schema" in run.failures[0]["error"]
    assert _entities(db_session, project) == []


def test_relationship_validation_rejects_cross_project_target_mapping(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.commit()
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account", "contact"],
        relationship_types=[("contact_at_account", "contact", "account")],
    )
    source = _datatable(
        db_session,
        project,
        name="Contacts",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
    )
    target = _datatable(
        db_session,
        other_project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
    )
    target_mapping = _mapping(
        db_session,
        target,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    config = {
        "entity_type": "contact",
        "identity_columns": ["contact_id"],
        "name_column": "full_name",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "contact_at_account",
                "source_columns": ["account_id"],
                "target_mapping_id": str(target_mapping.id),
                "target_identity_columns": ["account_id"],
            }
        ],
        "schema_fingerprint": schema_fingerprint(source),
    }

    with pytest.raises(MappingValidationError, match="different project or tenant"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=source,
            tenant_id=project.tenant_id,
            mapping_config=config,
        )
