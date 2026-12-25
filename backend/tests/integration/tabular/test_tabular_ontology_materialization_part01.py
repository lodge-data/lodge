"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_generate_proposal_records_llm_fallback_reason(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """When ``llm_config=None`` is passed alongside an
    ``llm_fallback_reason``, the saved proposal payload must surface
    that reason under ``proposal.proposal["llm_fallback_reason"]``.

    This is the contract the UI relies on: an operator who asked for
    the LLM (use_llm=true on POST) but got a rules-based proposal
    needs the reason on the proposal preview, otherwise they can't
    tell whether their agent config is wrong, the LLM hallucinated a
    column, or the JSON parser rejected the response.

    Without this assertion a future refactor that drops the kwarg
    from the proposal_payload would silently downgrade every UI
    fallback to "Rule-based proposal" with no explanation.
    """
    table = _datatable(
        db_session,
        project,
        name="Cryptocurrency Snapshots",
        columns=_columns("coin_id", "timestamp", "price"),
        pk_columns=["coin_id", "timestamp"],
    )
    profile = TabularOntologyProfile(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        schema_fingerprint=schema_fingerprint(table),
        profile_fingerprint="test-profile",
        row_count=table.row_count or 0,
        column_profiles=[
            {"name": "coin_id", "property_type": "string", "distinct_rate": 1.0},
            {"name": "timestamp", "property_type": "string", "distinct_rate": 1.0},
            {"name": "price", "property_type": "number", "distinct_rate": 0.9},
        ],
        candidate_keys=[],
        candidate_relationships=[],
        glossary_matches=[],
        warnings=[],
    )
    db_session.add(profile)
    db_session.flush()

    proposal = service.generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        llm_config=None,
        llm_fallback_reason=(
            "AI proposed identity column 'usd_price' which doesn't exist on this table."
        ),
    )

    assert proposal.proposal["proposed_by"] == "rules"
    assert "usd_price" in proposal.proposal["llm_fallback_reason"], (
        "Reason must name the offending column so the operator can act on it"
    )


def test_generate_proposal_omits_llm_fallback_reason_on_successful_llm_run(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The reason field is set ONLY when the LLM was attempted and
    fell back. A successful LLM run (llm_config not None) must leave
    it absent so the UI doesn't render a misleading "AI fell back"
    callout next to a successful AI proposal."""
    table = _datatable(
        db_session,
        project,
        name="Cryptocurrency Snapshots Two",
        columns=_columns("coin_id", "timestamp", "price"),
        pk_columns=["coin_id"],
    )
    profile = TabularOntologyProfile(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        schema_fingerprint=schema_fingerprint(table),
        profile_fingerprint="test-profile",
        row_count=0,
        column_profiles=[
            {"name": "coin_id", "property_type": "string"},
            {"name": "timestamp", "property_type": "string"},
            {"name": "price", "property_type": "number"},
        ],
        candidate_keys=[],
        candidate_relationships=[],
        glossary_matches=[],
        warnings=[],
    )
    db_session.add(profile)
    db_session.flush()

    proposal = service.generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        llm_config={
            "entity_type": "cryptocurrency",
            "display_name": "Cryptocurrency",
            "identity_columns": ["coin_id"],
            "name_column": None,
            "property_mappings": [{"property": "price", "column": "price", "type": "number"}],
            "relationship_mappings": [],
            "schema_fingerprint": profile.schema_fingerprint,
        },
        # Reason from a previous failed attempt -- the wiring must
        # ignore it when llm_config is non-None, otherwise the UI
        # would see a successful AI proposal AND a "fell back"
        # callout simultaneously.
        llm_fallback_reason="this should not appear in the saved payload",
    )

    assert proposal.proposal["proposed_by"] == "llm"
    assert "llm_fallback_reason" not in proposal.proposal


def test_wikidata_source_proposal_emits_qid_identifier_property(
    db_session: Session, project: Project, admin_user: User
) -> None:
    table = _datatable(
        db_session,
        project,
        name="Wikidata GLP-1 entities",
        columns=_columns(
            "item",
            "searchlabel",
            "itemlabel",
            "itemdescription",
            "type",
            "typelabel",
            "country",
            "countrylabel",
            "inception",
            "synced_at",
        ),
        pk_columns=["item"],
    )
    table.source_path = "wikidata:glp1_entities"
    db_session.add(table)
    db_session.commit()
    profile = _profile_for(table, [str(column["name"]) for column in table.columns])
    db_session.add(profile)
    db_session.flush()

    proposal = service.generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
    )

    config = proposal.mapping_config
    properties = {
        str(item["property"]): item
        for item in config["property_mappings"]
        if isinstance(item, dict)
    }
    assert config["entity_type"] == "wikidata_entity"
    assert config["identity_columns"] == ["item"]
    assert config["name_column"] == "itemlabel"
    assert config["aggregation"] == "latest_per_identity"
    assert config["latest_recency_column"] == "synced_at"
    assert properties["wikidata_qid"]["column"] == "item"
    assert properties["itemlabel"]["column"] == "itemlabel"


def test_proposal_defaults_aggregation_to_row_per_entity_for_backward_compat(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Existing call sites that don't pass ``aggregation_default`` must
    keep producing byte-identical mapping_configs aside from the new
    field. The runtime is unchanged in PR5b -- the materializer in
    PR5c branches on this field, but until then row_per_entity is the
    only behaviour that exists."""
    table = _datatable(
        db_session,
        project,
        name="Backwards Compat Default",
        columns=_columns("coin_id", "price"),
        pk_columns=["coin_id"],
    )
    profile = _profile_for(table, ["coin_id", "price"])
    db_session.add(profile)
    db_session.flush()

    proposal = service.generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
    )

    assert proposal.mapping_config["aggregation"] == "row_per_entity"


def test_proposal_uses_aggregation_default_from_caller(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The connector-aware path: the API handler reads
    ``Source.DEFAULT_ENTITY_MODEL`` and passes it through. This pins
    the contract so PR5e can plumb the lookup with confidence the
    field actually lands in the proposal."""
    table = _datatable(
        db_session,
        project,
        name="Time Series Override",
        columns=_columns("coin_id", "price"),
        pk_columns=["coin_id"],
    )
    profile = _profile_for(table, ["coin_id", "price"])
    db_session.add(profile)
    db_session.flush()

    proposal = service.generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        aggregation_default="time_series",
    )

    assert proposal.mapping_config["aggregation"] == "time_series"


def test_llm_proposal_aggregation_overrides_caller_default(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The LLM saw the schema + sample rows and made a deliberate
    choice; it should override a connector-side default that's only
    a hint. Resolution order: LLM > caller default > row_per_entity.
    This keeps an LLM that classified a Postgres table as a fact
    table (DEFAULT_ENTITY_MODEL=None) from being downgraded by a
    caller that defensively passes 'row_per_entity'."""
    table = _datatable(
        db_session,
        project,
        name="LLM Override",
        columns=_columns("coin_id", "price"),
        pk_columns=["coin_id"],
    )
    profile = _profile_for(table, ["coin_id", "price"])
    db_session.add(profile)
    db_session.flush()

    proposal = service.generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        llm_config={
            "entity_type": "cryptocurrency",
            "display_name": "Cryptocurrency",
            "identity_columns": ["coin_id"],
            "name_column": None,
            "property_mappings": [{"property": "price", "column": "price", "type": "number"}],
            "relationship_mappings": [],
            "schema_fingerprint": profile.schema_fingerprint,
            "aggregation": "time_series",
        },
        aggregation_default="row_per_entity",
    )

    assert proposal.mapping_config["aggregation"] == "time_series"


def test_validator_rejects_unknown_aggregation_value(db_session: Session, project: Project) -> None:
    """A typo'd aggregation value (e.g. 'time-series' with a hyphen
    instead of underscore) must raise rather than silently falling
    back to row_per_entity. Silent normalisation would mean the
    operator's intent to use time_series gets lost on save."""
    table = _datatable(
        db_session,
        project,
        name="Unknown Aggregation",
        columns=_columns("coin_id"),
    )
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time-series",  # hyphen instead of underscore
    }

    with pytest.raises(MappingValidationError, match="aggregation"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_validator_rejects_generated_metadata_columns(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["contact"]
    )
    table = _datatable(
        db_session,
        project,
        name="Joined Contacts",
        columns=_columns(
            "contact_id",
            "full_name",
            "row_id_x",
            "lodge_provider_evidence_refs",
            "agent_status",
            "confidence",
        ),
    )
    config = {
        "entity_type": "contact",
        "identity_columns": ["contact_id"],
        "name_column": "full_name",
        "property_mappings": [
            {"property": "confidence", "column": "confidence", "type": "number"},
            {"property": "agent_status", "column": "agent_status", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
    }

    with pytest.raises(MappingValidationError, match="Lodge metadata"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=config,
        )


def test_validator_accepts_missing_aggregation_for_legacy_mappings(
    db_session: Session, project: Project
) -> None:
    """Mappings approved before the aggregation field existed must
    still validate. Reading them via the service treats the absence
    as row_per_entity (the only existing behaviour). This is the
    backwards-compat anchor for the upcoming materializer changes."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _datatable(
        db_session,
        project,
        name="Legacy No Aggregation",
        columns=_columns("coin_id"),
    )
    legacy_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        # No "aggregation" key -- this is what the old schema looked like.
    }

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=legacy_config,
    )

    assert validation.entity_type == "cryptocurrency"
