"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_approval_auto_creates_missing_entity_type_in_tenant_library(
    db_session: Session,
    project: Project,
) -> None:
    """Approving a proposal whose entity_type isn't in the tenant
    ontology library yet creates it -- otherwise the proposer is
    pointless (operator would have to copy-paste the proposal into
    the Entity Types admin page just to approve it).

    The new EntityTypeDefinition's properties come from the
    proposal's property_mappings (datetime collapses to date and
    json collapses to string -- the library's enum is narrower than
    the mapping config's enum)."""
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "created_at", "metadata"),
        pk_columns=["account_id"],
        row_count=1,
    )
    config = {
        "entity_type": "account",
        "stratum": "world",
        "display_name": "Account",
        "identity_columns": ["account_id"],
        "name_column": "account_name",
        "property_mappings": [
            {"property": "created_at", "column": "created_at", "type": "datetime"},
            {"property": "metadata", "column": "metadata", "type": "json"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)

    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert mapping.status == "active"
    type_def = db_session.scalar(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.name == "account")
        .where(EntityTypeDefinition.tenant_id == project.tenant_id)
    )
    assert type_def is not None
    assert type_def.display_name == "Account"
    by_name = {p["name"]: p["type"] for p in type_def.properties}
    assert by_name == {"created_at": "date", "metadata": "json"}


def test_approval_reuses_existing_entity_type_in_tenant_library(
    db_session: Session,
    project: Project,
) -> None:
    """If the tenant entity type already exists, approval reuses it.
    Must NOT mutate the existing definition's properties; the type
    definition is the source of truth, not the per-mapping config."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    config = {
        "entity_type": "account",
        "stratum": "world",
        "display_name": "Account",
        "identity_columns": ["account_id"],
        "name_column": "account_name",
        "property_mappings": [
            {"property": "name", "column": "account_name", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)

    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert mapping.status == "active"
    types = list(
        db_session.scalars(
            select(EntityTypeDefinition).where(EntityTypeDefinition.name == "account")
        ).all()
    )
    assert len(types) == 1, "must not duplicate the existing type"
    # _seed_ontology creates the row with empty properties -- the
    # auto-create path must not have mutated it.
    assert types[0].properties == []


def test_materialization_still_strict_when_entity_type_deleted_post_approval(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The auto-create runs ONLY at approve time. If the entity type
    is deprecated / deleted between approval and re-materialization,
    the materializer must fail loudly rather than silently
    resurrecting it."""
    from backend.models.base import utcnow

    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    config = {
        "entity_type": "account",
        "stratum": "world",
        "display_name": "Account",
        "identity_columns": ["account_id"],
        "name_column": "account_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)
    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    # Operator deprecates the entity type via the admin UI.
    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "account")
    )
    assert type_def is not None
    type_def.deprecated_at = utcnow()
    db_session.add(type_def)
    db_session.commit()

    _patch_rows(monkeypatch, {table.id: [{"account_id": "a", "account_name": "A"}]})
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert run.status == "failed"
    error = (run.failures or [{}])[0].get("error") or ""
    assert "does not exist" in error


def test_approval_undeprecates_existing_deprecated_entity_type(
    db_session: Session,
    project: Project,
) -> None:
    """If a row exists for the proposed entity_type but was deprecated,
    approval undeprecates it rather than failing. Approval IS the
    operator's signal that the type is wanted again. Without this,
    auto-create's existence check would short-circuit and the
    validator would reject because deprecated rows don't pass the
    materializer's strict check."""
    from backend.models.base import utcnow

    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "account")
    )
    assert type_def is not None
    type_def.deprecated_at = utcnow()
    db_session.add(type_def)
    db_session.commit()

    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    config = {
        "entity_type": "account",
        "stratum": "world",
        "display_name": "Account",
        "identity_columns": ["account_id"],
        "name_column": "account_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)

    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert mapping.status == "active"
    db_session.refresh(type_def)
    assert type_def.deprecated_at is None, "deprecated row must be undeprecated on approve"


def test_approval_falls_back_to_humanised_name_when_display_name_missing(
    db_session: Session,
    project: Project,
) -> None:
    """Operator-friendly default: ``customer_account`` -> ``Customer
    Account`` when the proposal didn't set display_name. Otherwise
    the auto-created entity type would carry an empty/blank
    display_name which the admin UI would render as a blank cell."""
    table = _datatable(
        db_session,
        project,
        name="Customers",
        columns=_columns("account_id"),
        pk_columns=["account_id"],
        row_count=1,
    )
    config = {
        "entity_type": "customer_account",
        "stratum": "world",
        # display_name intentionally absent
        "identity_columns": ["account_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)

    approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "customer_account")
    )
    assert type_def is not None
    assert type_def.display_name == "Customer Account"


def test_approval_auto_creates_missing_relationship_types(
    db_session: Session,
    project: Project,
) -> None:
    """The proposer often emits relationship_type names like
    ``references_<other_table>`` that don't exist in the tenant
    library. Without auto-create, the validator rejects the approve
    call and the inline ``Generate & approve mapping`` button on
    /admin/pipelines fails. Approval should auto-create the missing
    relationship type from the proposal -- and the missing target
    entity type, so the relationship's to_entity_type ref resolves."""
    table = _datatable(
        db_session,
        project,
        name="Bitcoin",
        columns=_columns("coin_id", "symbol", "market_chart_id"),
        pk_columns=["coin_id"],
        row_count=1,
    )
    target_table = _datatable(
        db_session,
        project,
        name="Market Charts",
        columns=_columns("chart_id", "metric"),
        pk_columns=["chart_id"],
        row_count=1,
    )
    config = {
        "entity_type": "crypto_price_observation",
        "stratum": "world",
        "display_name": "Crypto Price Observation",
        "identity_columns": ["coin_id"],
        "name_column": "symbol",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "references_market_charts",
                "source_columns": ["market_chart_id"],
                "target_datatable_id": str(target_table.id),
                "target_identity_columns": ["chart_id"],
                "target_entity_type": "market_chart",
            }
        ],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)

    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert mapping.status == "active"
    rel_def = db_session.scalar(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.name == "references_market_charts"
        )
    )
    assert rel_def is not None
    assert rel_def.from_entity_type == "crypto_price_observation"
    assert rel_def.to_entity_type == "market_chart"
    assert rel_def.cardinality == "many_to_many"
    # Target entity type was also auto-created (placeholder, no
    # properties) so the relationship's to_entity_type ref resolves.
    target_type_def = db_session.scalar(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "market_chart")
    )
    assert target_type_def is not None


def test_approval_auto_creates_relationship_type_from_target_mapping(
    db_session: Session,
    project: Project,
) -> None:
    account_table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    account_mapping = _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=1,
    )
    config = {
        "entity_type": "contact",
        "stratum": "world",
        "display_name": "Contact",
        "identity_columns": ["contact_id"],
        "name_column": "full_name",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "contact_at_account",
                "source_columns": ["account_id"],
                "target_mapping_id": str(account_mapping.id),
                "target_identity_columns": ["account_id"],
            }
        ],
        "schema_fingerprint": schema_fingerprint(contact_table),
    }
    proposal = _proposal(db_session, contact_table, config)

    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert mapping.status == "active"
    rel_def = db_session.scalar(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.name == "contact_at_account"
        )
    )
    assert rel_def is not None
    assert rel_def.from_entity_type == "contact"
    assert rel_def.to_entity_type == "account"
