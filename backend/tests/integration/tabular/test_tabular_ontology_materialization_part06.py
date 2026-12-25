"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_latest_per_identity_dedupes_to_one_entity_per_identity(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four price snapshots over two coins -> 2 entities (one per
    coin). Each entity's price property reflects the *latest* row's
    value -- this is the contract that lets operators bind a fact
    table without exploding the entity layer."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"coin_id": "bitcoin", "timestamp": "2026-05-08T10:00:00Z", "price": 65000.0},
                {"coin_id": "bitcoin", "timestamp": "2026-05-08T11:00:00Z", "price": 65500.0},
                {"coin_id": "ethereum", "timestamp": "2026-05-08T10:00:00Z", "price": 3000.0},
                {"coin_id": "ethereum", "timestamp": "2026-05-08T11:00:00Z", "price": 3050.0},
            ]
        },
    )
    mapping = _crypto_observations_mapping(db_session, table)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed"
    assert run.entity_count == 2, "should produce 2 entities, not 4 (one per identity)"
    entities = _entities(db_session, project)
    by_coin = {e.properties["_tabular"]["identity"]["coin_id"]: e for e in entities}
    # Each entity's price is the latest-row value.
    assert by_coin["bitcoin"].properties["price"] == 65500.0
    assert by_coin["ethereum"].properties["price"] == 3050.0


def test_latest_per_identity_validator_requires_recency_column(
    db_session: Session, project: Project
) -> None:
    """The dedup pass orders by the recency column; without it the
    validator must refuse so an operator can't approve a mapping that
    would dedupe non-deterministically (input order varies between
    Parquet and live Postgres reads)."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "latest_per_identity",
        # latest_recency_column intentionally absent
    }

    with pytest.raises(MappingValidationError, match="latest_recency_column"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_latest_per_identity_validator_rejects_recency_column_in_identity(
    db_session: Session, project: Project
) -> None:
    """Recency column can't also be in identity_columns -- the
    identity tuple defines the bucket, the recency column orders
    within it. Letting them overlap would mean the dedup pass picks
    one row per (coin_id, timestamp) which is the same as
    row_per_entity, defeating the point."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id", "timestamp"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "latest_per_identity",
        "latest_recency_column": "timestamp",
    }

    with pytest.raises(MappingValidationError, match="cannot also be in identity_columns"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_other_aggregations_reject_recency_column(db_session: Session, project: Project) -> None:
    """``latest_recency_column`` only makes sense for
    latest_per_identity. Setting it on a row_per_entity mapping would
    be a silent no-op that misleads operators about how the data is
    being materialized -- reject explicitly."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
        "latest_recency_column": "timestamp",  # not valid for this aggregation
    }

    with pytest.raises(MappingValidationError, match="only valid"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_time_series_materializer_creates_one_entity_per_identity_with_refs(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four price snapshots over two coins under time_series ->
    2 entities, one shared property definition, and 2 source refs.

    The whole point of the time-series aggregation: the per-row price
    history NEVER gets duplicated into the entity layer. Each entity
    gets a *pointer* into the source DataTable, resolved at read time
    via DuckDB-on-Parquet. The dataset stays the dataset."""
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"coin_id": "bitcoin", "timestamp": "2026-05-08T10:00:00Z", "price": 65000.0},
                {"coin_id": "bitcoin", "timestamp": "2026-05-08T11:00:00Z", "price": 65500.0},
                {"coin_id": "ethereum", "timestamp": "2026-05-08T10:00:00Z", "price": 3000.0},
                {"coin_id": "ethereum", "timestamp": "2026-05-08T11:00:00Z", "price": 3050.0},
            ]
        },
    )
    mapping = _crypto_observations_time_series_mapping(db_session, table)
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed", run.failures
    assert run.entity_count == 2, "one entity per identity, not per row"
    definitions = db_session.scalars(
        select(EntityTimeSeriesPropertyDefinition).where(
            col(EntityTimeSeriesPropertyDefinition.mapping_id) == mapping.id
        )
    ).all()
    assert len(definitions) == 1
    definition = definitions[0]
    assert (definition.property_name, definition.timestamp_column, definition.value_column) == (
        "price", "timestamp", "price"
    )
    assert definition.value_type == "number"
    refs = db_session.scalars(
        select(EntityTimeSeriesSourceRef).where(
            col(EntityTimeSeriesSourceRef.mapping_id) == mapping.id
        )
    ).all()
    assert len(refs) == 2, "one source ref per entity identity"
    by_identity = {r.identity_filter["coin_id"]: r for r in refs}
    assert {"bitcoin", "ethereum"} == set(by_identity.keys())
    assert {ref.datatable_id for ref in refs} == {table.id}
    # The HISTORY stays in the table (the refs are how it comes back at read
    # time), but each entity carries the LATEST value as a scalar shadow --
    # that one value is what makes a time-series property behave like any
    # other in facets, property filters, colour-by, and geo bindings.
    entities = _entities(db_session, project)
    latest_by_identity = {
        (e.properties or {}).get("_tabular", {}).get("identity", {}).get("coin_id"): (
            e.properties or {}
        ).get("price")
        for e in entities
    }
    assert latest_by_identity == {"bitcoin": 65500.0, "ethereum": 3050.0}, (
        "entity.properties must carry the latest observation per time-series "
        "property (and only the latest -- history lives behind the ref)"
    )


@pytest.mark.parametrize(
    ("overrides", "expected_modes"),
    [
        ({}, ("row", "deferred")),
        (
            {
                "property_provenance_mode": "property",
                "profile_consolidation_mode": "inline",
            },
            ("property", "inline"),
        ),
    ],
)
def test_time_series_read_model_defaults_and_explicit_overrides(
    db_session: Session,
    project: Project,
    overrides: dict[str, str],
    expected_modes: tuple[str, str],
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    mapping = _crypto_observations_time_series_mapping(db_session, table)
    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config={**mapping.mapping_config, **overrides},
    )

    assert (
        validation.property_provenance_mode,
        validation.profile_consolidation_mode,
    ) == expected_modes


def test_time_series_re_materialization_replaces_refs_for_mapping(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second run updates retained refs and drops source identities now absent."""
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    rows = [
        {"coin_id": "bitcoin", "timestamp": "2026-05-08T10:00:00Z", "price": 65000.0},
        {"coin_id": "ethereum", "timestamp": "2026-05-08T10:00:00Z", "price": 3000.0},
    ]
    _patch_rows(monkeypatch, {table.id: rows})
    mapping = _crypto_observations_time_series_mapping(db_session, table)

    first_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert first_run.status == "completed"
    first_refs = db_session.scalars(
        select(EntityTimeSeriesSourceRef).where(
            col(EntityTimeSeriesSourceRef.mapping_id) == mapping.id
        )
    ).all()
    first_ref_ids = {ref.identity_filter["coin_id"]: ref.id for ref in first_refs}
    assert set(first_ref_ids) == {"bitcoin", "ethereum"}

    rows.pop()
    second_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert second_run.status == "completed"

    refs = db_session.scalars(
        select(EntityTimeSeriesSourceRef).where(
            col(EntityTimeSeriesSourceRef.mapping_id) == mapping.id
        )
    ).all()
    assert len(refs) == 1, "must be exactly one ref per identity after re-materialization"
    assert refs[0].id == first_ref_ids["bitcoin"], "unchanged refs must be updated in place"


def test_time_series_validator_requires_time_series_properties(
    db_session: Session, project: Project
) -> None:
    """time_series aggregation REQUIRES a non-empty
    time_series_properties list -- without it the materializer would
    create one Entity per identity with no queryable history, which
    is just a worse latest_per_identity. Reject at validation."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time_series",
        # time_series_properties intentionally absent
    }

    with pytest.raises(MappingValidationError, match="time_series_properties"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_time_series_validator_rejects_unknown_columns(
    db_session: Session, project: Project
) -> None:
    """Each time_series_properties entry's timestamp/value column must
    exist on the DataTable -- otherwise the materializer would write
    refs that produce DuckDB 'unknown column' errors at read time."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": "price",
                "timestamp_column": "nonexistent_ts",
                "value_column": "price",
                "value_type": "number",
            }
        ],
    }

    with pytest.raises(MappingValidationError, match="not on this DataTable"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_time_series_validator_rejects_value_column_in_static_properties(
    db_session: Session, project: Project
) -> None:
    """A column can't be both a static property_mapping and a
    time-series value_column -- the materializer would store the
    column twice (once as a per-entity property, once as a TS ref)
    and the operator would be unable to tell which one drives the
    UI. Reject at validation."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [{"property": "price", "column": "price", "type": "number"}],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": "price_history",
                "timestamp_column": "timestamp",
                "value_column": "price",
                "value_type": "number",
            }
        ],
    }

    with pytest.raises(MappingValidationError, match="static property_mapping"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )


def test_other_aggregations_reject_time_series_properties(
    db_session: Session, project: Project
) -> None:
    """time_series_properties is only valid when aggregation is
    time_series. Setting it on row_per_entity would silently no-op
    (the materializer wouldn't know what to do with them) and
    mislead operators about how the data is being materialized."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["cryptocurrency"],
    )
    table = _crypto_observations_table(db_session, project)
    bad_config = {
        "entity_type": "cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
        "time_series_properties": [
            {
                "property": "price",
                "timestamp_column": "timestamp",
                "value_column": "price",
                "value_type": "number",
            }
        ],
    }

    with pytest.raises(MappingValidationError, match="only valid when aggregation is"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=bad_config,
        )
