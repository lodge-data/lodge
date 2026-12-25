"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.timeseries import cache_normalized
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_time_series_reuses_existing_entity_with_unique_identifier(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A derived time series attaches to the canonical entity, never a duplicate."""

    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["person"],
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="court_metrics_player_id",
        display_name="Court Metrics player ID",
    )
    player = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jonah Tansley",
        aliases=["Jonah Tansley"],
        properties={"playerid": "1309465"},
    )
    db_session.add(namespace)
    db_session.add(player)
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=player.id,
            entity_type_name="person",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="1309465",
            normalized_value="1309465",
            validation_status="valid",
        )
    )
    table = _datatable(
        db_session,
        project,
        name="Player season ratings",
        columns=[
            {"name": "player_id", "type": "TEXT"},
            {"name": "player_name", "type": "TEXT"},
            {"name": "observed_at", "type": "TIMESTAMP"},
            {"name": "rating", "type": "NUMERIC"},
        ],
        row_count=1,
    )
    monkeypatch.setattr(cache_normalized, "rebuild_normalized_cache", lambda *args, **kwargs: None)
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Player season ratings mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "person",
            "identity_columns": ["player_id"],
            "name_column": "player_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "time_series",
            "identity_resolution": {
                "identifier_claims": [
                    {
                        "namespace": namespace.name,
                        "column": "player_id",
                        "role": "entity_unique",
                        "confidence": 1,
                    }
                ]
            },
            "time_series_properties": [
                {
                    "property": "sp_production_rating",
                    "timestamp_column": "observed_at",
                    "value_column": "rating",
                    "value_type": "number",
                }
            ],
        },
    )
    db_session.add(mapping)
    db_session.commit()
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "player_id": "1309465",
                    "player_name": "Jonah Tansley",
                    "observed_at": "2024-10-30T00:00:00Z",
                    "rating": 0.789,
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

    assert run.status == "completed", run.failures
    people = [entity for entity in _entities(db_session, project) if entity.entity_type == "person"]
    assert [entity.id for entity in people] == [player.id]
    assert people[0].source_mapping_id is None
    contribution = db_session.exec(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == mapping.id
        )
    ).one()
    assert contribution.entity_id == player.id
    ref = db_session.exec(
        select(EntityTimeSeriesSourceRef).where(
            col(EntityTimeSeriesSourceRef.mapping_id) == mapping.id
        )
    ).one()
    assert ref.entity_id == player.id

    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert rerun.status == "completed", rerun.failures
    people = [entity for entity in _entities(db_session, project) if entity.entity_type == "person"]
    assert [entity.id for entity in people] == [player.id]
    assert people[0].source_mapping_id is None


def test_time_series_fails_run_on_invariant_violation(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runtime guard: a legacy mapping with aggregation=time_series
    but no time_series_properties (manual DB edit, validation bypass)
    fails the run record in place rather than silently producing
    one-entity-per-identity with no queryable history."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    _patch_rows(
        monkeypatch,
        {table.id: [{"coin_id": "bitcoin", "timestamp": "t1", "price": 1}]},
    )
    # Bypass validation by writing the bad mapping straight to the DB.
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "cryptocurrency",
            "display_name": "Cryptocurrency",
            "identity_columns": ["coin_id"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "time_series",
            # time_series_properties intentionally absent
        },
    )
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(mapping)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "failed"
    error_text = " ".join((f.get("error") or "") for f in (run.failures or []))
    assert "time_series_properties" in error_text


def test_row_per_entity_materializes_without_cardinality_override(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valid entity rows are never refused based on an arbitrary count."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts Big",
        columns=_columns("account_id"),
        pk_columns=["account_id"],
        row_count=26,
    )
    fake_rows = [{"account_id": f"id-{i}"} for i in range(26)]
    _patch_rows(monkeypatch, {table.id: fake_rows})
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column=None,
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed", run.failures
    assert run.entity_count == 26


def test_latest_per_identity_fails_run_on_invariant_violation(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The materializer's invariant guard for legacy mappings: if a
    ``latest_per_identity`` mapping somehow has no
    ``latest_recency_column`` (legacy DB row, manual edit, validation
    bypass), the run record fails in place with an actionable error
    -- not a silent first-seen-wins degradation that would produce
    wrong results forever.

    Constructed deliberately to bypass ``_validate_latest_recency_column``
    by writing the invalid mapping directly to the DB; without the
    runtime guard, dedup would degrade silently.
    """
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    _patch_rows(
        monkeypatch,
        {table.id: [{"coin_id": "bitcoin", "timestamp": "t1", "price": 1}]},
    )
    # Write a mapping with aggregation=latest_per_identity but NO
    # latest_recency_column. Bypasses the validator (which would
    # have rejected this) by going straight to the model layer.
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "cryptocurrency",
            "display_name": "Cryptocurrency",
            "identity_columns": ["coin_id"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "latest_per_identity",
            # latest_recency_column intentionally absent -- the
            # invariant the runtime guard catches.
        },
    )
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(mapping)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    # The validator catches it first now (called from inside
    # materialize_tabular_ontology_mapping). Either way -- validator
    # rejection or runtime guard -- the run must end in 'failed' with
    # a message naming latest_recency_column so the operator can fix
    # the mapping.
    assert run.status == "failed"
    error_text = " ".join((f.get("error") or "") for f in (run.failures or []))
    assert "latest_recency_column" in error_text


def test_row_per_entity_under_ceiling_unaffected(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal natural-entity table still materializes unchanged."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts Small",
        columns=_columns("account_id"),
        pk_columns=["account_id"],
        row_count=100,
    )
    _patch_rows(monkeypatch, {table.id: [{"account_id": f"id-{i}"} for i in range(100)]})
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column=None,
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed"
    assert run.entity_count == 100


def test_validator_accepts_name_template_with_real_columns(
    db_session: Session, project: Project
) -> None:
    """name_template must accept any combination of real columns,
    rendered Python str.format-style. The validator should pin every
    {token} to a column on the source DataTable."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "last_name", "position"),
    )
    config = {
        "entity_type": "recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "name_template": "{first_name} {last_name}",
        "property_mappings": [],
        "relationship_mappings": [],
        "allow_no_property_mappings": True,
        "schema_fingerprint": schema_fingerprint(table),
    }
    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=config,
    )
    assert validation.name_template == "{first_name} {last_name}"


def test_validator_rejects_name_template_referencing_unknown_column(
    db_session: Session, project: Project
) -> None:
    """A typo in a template token (e.g. {firstname} instead of
    {first_name}) must fail at approve time, not silently render as
    empty at materialize time."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "last_name"),
    )
    config = {
        "entity_type": "recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "name_template": "{first_name} {lastname}",  # typo
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    with pytest.raises(MappingValidationError, match="lastname"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=config,
        )


def test_validator_rejects_name_template_with_format_spec(
    db_session: Session, project: Project
) -> None:
    """Format specs like {x:.2f} or attribute access like {a.b} must
    be rejected -- they bypass the column-validation path and could
    surface arbitrary row attributes at render time."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "rating"),
    )
    config = {
        "entity_type": "recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "name_template": "Rating {rating:.2f}",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    with pytest.raises(MappingValidationError, match="unsupported placeholder"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=config,
        )


def test_validator_rejects_name_template_with_no_tokens(
    db_session: Session, project: Project
) -> None:
    """A template with no {column} tokens is meaningless -- the
    canonical_name would be the same string for every entity."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id"),
    )
    config = {
        "entity_type": "recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "name_template": "Recruit",  # no {tokens}
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    with pytest.raises(MappingValidationError, match="reference at least one column"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=config,
        )
