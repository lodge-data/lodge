"""Exact reuse certificates preserve packed values through real database reads."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.tables.entity_timeseries_cache import (
    EntityTimeSeriesCache,
    EntityTimeSeriesSourceCache,
)
from backend.models.tables.entity_timeseries_cache_reuse import EntityTimeSeriesCacheReuse
from backend.modules.ontology.timeseries import cache_normalized
from backend.modules.ontology.timeseries.cache_read import load_cached_series
from backend.modules.ontology.timeseries.cache_window_read import load_cached_series_window
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.cohort import (
    discover_cached_cohort_sources,
    summarize_cached_cohort,
)
from backend.modules.ontology.timeseries.snapshot_cache_read import load_cached_snapshots
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_read import summarize_cached_series
from tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def test_certified_cache_reads_and_metadata_scan_preserve_values(db_session, project, monkeypatch):
    table, source, coverage, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    property_cache = db_session.exec(
        select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
    ).one()
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    old_fingerprint = "a" * 64
    # Seed a certificate explicitly to exercise the consumer contract.
    # Give both stored projections an older definition and source revision.
    source.updated_at = utcnow() + timedelta(seconds=1)
    for cache in (property_cache, matrix):
        cache.definition_fingerprint = old_fingerprint
        db_session.add(cache)
    db_session.add(source)
    db_session.commit()
    before = (list(property_cache.value_number), list(matrix.value_number))
    for timestamp in {property_cache.updated_at, matrix.updated_at}:
        db_session.add(
            EntityTimeSeriesCacheReuse(
                source_ref_id=source.id,
                cache_fingerprint=old_fingerprint,
                cache_updated_at=timestamp,
                definition_fingerprint=source.definition_fingerprint,
                source_transaction_id=table.live_transaction_id,
                source_updated_at=source.updated_at,
                identity_filter_key=source.identity_filter_key,
                verified_at=utcnow(),
                materialization_run_id=coverage.materialization_run_id,
            )
        )
    db_session.commit()

    def forbidden_source_read(*_args, **_kwargs):
        raise AssertionError("Reuse must not reopen the source file")

    monkeypatch.setattr(cache_normalized, "mapped_source", forbidden_source_read)
    statements = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith("SELECT") and "entity_timeseries_source_cache" in statement:
            statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        result = rebuild_cache_for_mapping(
            db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    result.require_complete()
    assert result.rows_written == result.matrix_rows_written == 0
    assert result.refs_reused == result.matrix_rows_reused == 1
    verified = cache_normalized.rebuild_normalized_cache(
        db_session,
        mapping_id=mapping.id,
        tenant_id=project.tenant_id,
        now=utcnow(),
        verify_only=True,
    )
    verified.require_complete()
    assert verified == result
    assert statements
    assert all("value_number" not in query and "observed_at" not in query for query in statements)
    assert load_cached_series(db_session, refs=[ref])[ref.id].values == [3.0, 9.0]
    assert (property_cache.value_number, matrix.value_number) == before
    start, end = (
        datetime(2023, 1, 1, tzinfo=timezone.utc),
        datetime(2023, 3, 31, tzinfo=timezone.utc),
    )
    assert load_cached_series_window(db_session, refs=[ref], start=start, end=end)[
        ref.id
    ].values == [3.0, 9.0]
    assert load_cached_snapshots(db_session, refs=[ref], as_of=end)[ref.id].value == 9.0
    request = HistorySummaryRequest(start=start, end=end, anchor_property="score")
    summaries = summarize_cached_series(
        db_session, refs_by_owner={ref.entity_id: [ref]}, request=request
    )
    assert summaries[ref.entity_id][0]["values"]["score"]["sum"] == 12.0
    sources = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=request,
        property_names=["score"],
        group_filters={},
    )
    assert [row.source_ref_id for row in sources] == [source.id]
    # Exercise both the source matrix plan and property-cache fallback.
    for use_matrix in (True, False):
        if not use_matrix:
            db_session.delete(matrix)
            db_session.flush()
        summaries = summarize_cached_cohort(
            db_session,
            sources=sources,
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names=["score"],
            request=request,
            group_filters={},
        )
        assert summaries[ref.entity_id][0]["values"]["score"]["sum"] == 12.0

    source.updated_at += timedelta(seconds=1)
    db_session.add(source)
    db_session.commit()
    assert load_cached_series(db_session, refs=[ref]) == {}
    with pytest.raises(AssertionError, match="must not reopen"):
        rebuild_cache_for_mapping(
            db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )


@pytest.mark.parametrize("missing", ["property", "matrix", "coverage", "freshness"])
def test_verification_refuses_rebuild(db_session, project, monkeypatch, missing):
    _, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    if missing == "property":
        db_session.delete(
            db_session.exec(
                select(EntityTimeSeriesCache).where(
                    EntityTimeSeriesCache.source_ref_id == source.id
                )
            ).one()
        )
    elif missing == "matrix":
        db_session.delete(db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at")))
    elif missing == "coverage":
        db_session.delete(coverage)
    else:
        source.updated_at = utcnow() + timedelta(seconds=1)
        db_session.add(source)
    db_session.commit()

    def forbidden_source_read(*_args, **_kwargs):
        raise AssertionError("Verification must not open source data")

    monkeypatch.setattr(cache_normalized, "mapped_source", forbidden_source_read)
    with pytest.raises(ValueError, match="Cache verification"):
        cache_normalized.rebuild_normalized_cache(
            db_session,
            mapping_id=mapping.id,
            tenant_id=project.tenant_id,
            now=utcnow(),
            verify_only=True,
        )


def test_metadata_verification_honors_worker_cancellation(db_session, project, monkeypatch):
    _, _, _, mapping, _ = prepare(db_session, project, monkeypatch)
    checkpoints = []

    def cancelled(processed, total, written):
        checkpoints.append((processed, total, written))
        raise RuntimeError("worker cancelled")

    with pytest.raises(RuntimeError, match="worker cancelled"):
        cache_normalized.rebuild_normalized_cache(
            db_session,
            mapping_id=mapping.id,
            tenant_id=project.tenant_id,
            now=utcnow(),
            checkpoint=cancelled,
            verify_only=True,
        )
    assert checkpoints == [(1, 1, 0)]
