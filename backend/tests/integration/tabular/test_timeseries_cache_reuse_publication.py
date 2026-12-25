"""Publish reuse evidence from a real completed cache build, without source reads."""

import uuid
from copy import deepcopy
from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.tables.entity_timeseries_cache import (
    EntityTimeSeriesCache,
    EntityTimeSeriesSourceCache,
)
from backend.models.tables.entity_timeseries_cache_reuse import EntityTimeSeriesCacheReuse
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesPropertyDefinition
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
)
from backend.modules.ontology.timeseries import cache_normalized
from backend.modules.ontology.timeseries.cache_completion import record_cache_completion
from backend.modules.ontology.timeseries.cache_reuse_publication import publish_cache_reuse
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


def test_metadata_verification_restricts_both_join_inputs(db_session, project, monkeypatch):
    from sqlalchemy import event

    args, source = seeded_publication(db_session, project, monkeypatch)
    publish_cache_reuse(db_session, **args)
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "JOIN entity_timeseries_source_refs ON" in statement:
            queries.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = cache_normalized.rebuild_normalized_cache(
            db_session,
            mapping_id=args["mapping"].id,
            tenant_id=project.tenant_id,
            now=utcnow(),
            verify_only=True,
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    result.require_complete()
    assert result.refs_reused == result.matrix_rows_reused == 1
    assert len(queries) == 2
    # A cache-only IN filter lets PostgreSQL sort the entire source/definition
    # join. Both metadata paths must constrain the source side before joining.
    assert all("WHERE entity_timeseries_source_refs.id IN (" in query for query in queries)
    assert cache_normalized._METADATA_BATCH_SIZE <= 128


def seeded_publication(session, project, monkeypatch):
    table, source, coverage, mapping, _ = prepare(session, project, monkeypatch)
    previous = deepcopy(mapping.mapping_config["time_series_properties"])
    config = deepcopy(mapping.mapping_config)
    config["time_series_properties"][0]["shadow"] = "sum"
    mapping.mapping_config = config
    source.identity_filter_key = _identity_filter_key(source.identity_filter)
    binding = session.exec(
        select(EntityTabularContribution).where(
            EntityTabularContribution.entity_id == source.entity_id
        )
    ).one()
    binding.row_key = _row_key(table.id, source.identity_filter)
    session.add_all([mapping, source, binding])
    session.commit()
    # The historical builder reads normalized definitions. A changed scalar
    # shadow does not alter those packed values or their source identity.
    result = rebuild_cache_for_mapping(
        session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    publication = session.get(TabularOntologyMaterializationRun, coverage.materialization_run_id)
    record_cache_completion(session, mapping=mapping, run=publication, result=result)
    publication.completed_at = utcnow()
    session.add(publication)
    session.commit()
    fingerprint = definition_fingerprint(config["time_series_properties"])
    definition = session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).one()
    definition.definition_fingerprint = fingerprint
    definition.shadow = "sum"
    source.definition_fingerprint = coverage.definition_fingerprint = fingerprint
    source.updated_at = utcnow()
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        source_transaction_id=table.live_transaction_id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        lease_token=uuid.uuid4(),
    )
    session.add_all([definition, source, coverage, run])
    session.commit()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Certificate publication must not read source observations")

    monkeypatch.setattr(cache_normalized, "mapped_source", forbidden)
    return dict(
        mapping=mapping,
        table=table,
        run=run,
        publication=publication,
        previous_properties=previous,
        phase_checkpoint=session.commit,
    ), source


def test_published_reuse_preserves_values_and_is_repeatable(db_session, project, monkeypatch):
    args, source = seeded_publication(db_session, project, monkeypatch)
    before = (
        db_session.exec(
            select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
        )
        .one()
        .model_dump()
    )
    assert publish_cache_reuse(db_session, **args) > 0
    assert publish_cache_reuse(db_session, **args) == 0
    result = cache_normalized.rebuild_normalized_cache(
        db_session,
        mapping_id=args["mapping"].id,
        tenant_id=project.tenant_id,
        now=utcnow(),
        verify_only=True,
    )
    result.require_complete()
    assert result.refs_reused == result.matrix_rows_reused == 1
    assert result.rows_written == result.matrix_rows_written == 0
    assert (
        db_session.exec(
            select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
        )
        .one()
        .model_dump()
        == before
    )
    assert args["run"].status == "running"


@pytest.mark.parametrize(
    "damage",
    [
        "identity",
        "transaction",
        "late_cache",
        "missing_matrix",
        "failed_publication",
        "late_source",
        "changed_values",
        "unleased",
        "binding_transaction",
    ],
)
def test_publication_rejects_unproven_values(db_session, project, monkeypatch, damage):
    args, source = seeded_publication(db_session, project, monkeypatch)
    cache = db_session.exec(
        select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
    ).one()
    if damage == "identity":
        source.identity_filter = {"playerid": 2}
        source.identity_filter_key = _identity_filter_key(source.identity_filter)
        db_session.add(source)
    elif damage == "transaction":
        cache.source_transaction_id = uuid.uuid4()
        db_session.add(cache)
    elif damage == "late_cache":
        cache.updated_at = utcnow() + timedelta(seconds=1)
        db_session.add(cache)
    elif damage == "missing_matrix":
        db_session.delete(db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at")))
    elif damage == "failed_publication":
        args["publication"].status = "failed"
        db_session.add(args["publication"])
    elif damage == "late_source":
        source.created_at = utcnow() + timedelta(seconds=1)
        db_session.add(source)
    elif damage == "changed_values":
        args["previous_properties"][0]["value_column"] = "other_input"
    elif damage == "binding_transaction":
        binding = db_session.exec(
            select(EntityTabularContribution).where(
                EntityTabularContribution.entity_id == source.entity_id
            )
        ).one()
        binding.source_transaction_id = None
        db_session.add(binding)
    else:
        args["run"].lease_token = None
        db_session.add(args["run"])
    db_session.commit()
    with pytest.raises(ValueError):
        publish_cache_reuse(db_session, **args)
    assert db_session.exec(select(EntityTimeSeriesCacheReuse)).all() == []


def test_the_database_refuses_a_cached_value_moved_to_another_tenant(
    db_session, project, monkeypatch
):
    _, source = seeded_publication(db_session, project, monkeypatch)
    cache = db_session.exec(
        select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
    ).one()
    cache.tenant_id = uuid.uuid4()
    db_session.add(cache)
    with pytest.raises(IntegrityError, match="access parent belongs to another tenant"):
        db_session.flush()
    db_session.rollback()


def test_publication_never_overwrites_a_different_certificate(db_session, project, monkeypatch):
    args, source = seeded_publication(db_session, project, monkeypatch)
    publish_cache_reuse(db_session, **args)
    saved = db_session.exec(select(EntityTimeSeriesCacheReuse)).first()
    before = saved.model_dump()
    source.updated_at = utcnow() + timedelta(seconds=1)
    db_session.add(source)
    db_session.commit()
    with pytest.raises(ValueError, match="different source revision"):
        publish_cache_reuse(db_session, **args)
    db_session.refresh(saved)
    assert saved.model_dump() == before


def test_publication_checks_cancellation_before_writing(db_session, project, monkeypatch):
    args, _ = seeded_publication(db_session, project, monkeypatch)

    def cancelled():
        raise RuntimeError("lease cancelled")

    args["phase_checkpoint"] = cancelled
    with pytest.raises(RuntimeError, match="lease cancelled"):
        publish_cache_reuse(db_session, **args)
    assert db_session.exec(select(EntityTimeSeriesCacheReuse)).all() == []
