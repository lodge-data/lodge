"""Build packed caches directly from normalized source buckets and definitions."""

from collections import defaultdict
from contextlib import ExitStack
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlmodel import col

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.tables.data_tables import DataTable
from backend.models.tables.entity_timeseries_cache import (
    EntityTimeSeriesCache as Cache,
)
from backend.models.tables.entity_timeseries_cache import (
    EntityTimeSeriesSourceCache as SourceCache,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition as Definition,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRef as Source,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRefCoverage as Coverage,
)
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_clause
from backend.modules.ontology.timeseries.cache_source import (
    identity_key,
    mapped_source,
    prepare_series,
)
from backend.modules.ontology.timeseries.source_matrix_cache import rebuild_source_matrix_cache
from backend.modules.ontology.timeseries.source_refs import source_property_view

_SOURCE_PAGE_SIZE = 128
# Each source can have hundreds of properties. Bound metadata joins as well as
# value reads, and pin both join inputs to the page to avoid whole-source sorts.
_METADATA_BATCH_SIZE = _SOURCE_PAGE_SIZE


def rebuild_normalized_cache(
    session, *, mapping_id, tenant_id, now, checkpoint=None, progress=None, verify_only=False
):
    """Build normalized caches, or verify complete metadata without opening sources.

    Recovery uses ``verify_only`` to refuse missing or stale caches rather than
    silently rebuilding them. Ordinary callers retain the legacy fallback.
    """
    from backend.modules.ontology.timeseries.cache_write import (
        CacheBuildResult,
        rebuild_cache_for_refs,
    )

    coverage = (
        session.execute(
            select(Coverage).where(
                Coverage.mapping_id == mapping_id,
                exact_branch_scope_clause(Coverage),
            )
        )
        .scalars()
        .one_or_none()
    )
    if coverage is None:
        if verify_only:
            raise ValueError("Cache verification requires published normalized source coverage")
        return None
    if coverage.materialization_run_id is None:
        raise ValueError("Time-series source coverage has not been published")
    if tenant_id is not None and tenant_id != coverage.tenant_id:
        raise ValueError("Time-series cache tenant does not match source coverage")
    coverage = SimpleNamespace(**coverage.model_dump())
    definitions = list(
        session.execute(
            select(Definition).where(
                Definition.mapping_id == mapping_id,
                exact_branch_scope_clause(Definition),
                Definition.definition_fingerprint == coverage.definition_fingerprint,
                Definition.project_id == coverage.project_id,
                col(Definition.tenant_id).is_not_distinct_from(coverage.tenant_id),
            )
        ).scalars()
    )
    if len(definitions) != coverage.definition_count:
        raise ValueError("Incomplete time-series property definitions")
    definitions = [SimpleNamespace(**definition.model_dump()) for definition in definitions]
    query = select(Source).where(
        Source.mapping_id == mapping_id,
        exact_branch_scope_clause(Source),
        Source.project_id == coverage.project_id,
        col(Source.tenant_id).is_not_distinct_from(coverage.tenant_id),
    )
    sample = session.execute(query.limit(1)).scalars().first()
    if sample is None:
        if coverage.source_count:
            raise ValueError("Published time-series sources are missing")
        return CacheBuildResult(0, 0, 0)
    table_model = session.get(DataTable, sample.datatable_id)
    if (
        table_model is None
        or table_model.archived_at is not None
        or table_model.project_id != coverage.project_id
        or table_model.tenant_id != coverage.tenant_id
    ):
        raise ValueError("Time-series cache source is unavailable or outside its scope")
    if table_model.live_transaction_id is None:
        raise ValueError("Time-series cache source has no committed transaction")
    # Keep the source transaction pinned even when an operator commits checkpoints.
    table_model = DataTable(**table_model.model_dump())
    identity_columns = sorted(sample.identity_filter)
    groups = defaultdict(list)
    for definition in definitions:
        groups[definition.timestamp_column].append(definition)
    columns = list(
        dict.fromkeys(
            [
                *identity_columns,
                *groups,
                *(definition.value_column for definition in definitions),
            ]
        )
    )

    # Phase 1: a metadata-only scan (contract checks + freshness) over every
    # source. No source file I/O happens here -- the source's physical
    # layout is irrelevant to a Postgres freshness lookup -- so it is cheap
    # even at 100k+ sources, and it tells us up front whether the (large)
    # source file needs to be touched at all.
    all_sources: list = []
    pending_ids: set = set()
    matrix_pending_ids: dict = {stamp: set() for stamp in groups}
    reused = matrix_checked = matrix_reused = 0
    cursor = None
    while True:
        page_query = query.order_by(Source.id).limit(_METADATA_BATCH_SIZE)
        if cursor is not None:
            page_query = page_query.where(Source.id > cursor)
        batch = list(session.execute(page_query).scalars())
        if not batch:
            break
        for source in batch:
            if (
                source.datatable_id != table_model.id
                or sorted(source.identity_filter) != identity_columns
                or source.definition_fingerprint != coverage.definition_fingerprint
            ):
                raise ValueError("Time-series source contract changed during cache build")
        # Completed cache rows are durable checkpoints. Count only properties
        # belonging to the published definition, with the same pinned input.
        fresh = (
            dict(
                session.execute(
                    select(Cache.source_ref_id, func.count(func.distinct(Cache.property_name)))
                    .join(Source, Source.id == Cache.source_ref_id)
                    .join(
                        Definition,
                        (
                            (Definition.mapping_id == Source.mapping_id)
                            & exact_branch_scope_clause(Definition)
                            & (Definition.definition_fingerprint == Source.definition_fingerprint)
                            & (Definition.property_name == Cache.property_name)
                            & (Definition.value_type == Cache.value_type)
                        ),
                    )
                    .where(
                        Source.id.in_([source.id for source in batch]),
                        Cache.source_ref_id.in_([source.id for source in batch]),
                        Cache.mapping_id == mapping_id,
                        Cache.entity_id == Source.entity_id,
                        col(Cache.tenant_id).is_not_distinct_from(coverage.tenant_id),
                        Cache.source_transaction_id == table_model.live_transaction_id,
                        cache_freshness_clause(Cache, Source),
                    )
                    .group_by(Cache.source_ref_id)
                ).all()
            )
            if table_model.live_transaction_id is not None
            else {}
        )
        batch_by_id = {source.id: source for source in batch}
        for source in batch:
            if fresh.get(source.id) != len(definitions):
                pending_ids.add(source.id)
        reused += sum(1 for source in batch if source.id not in pending_ids) * len(definitions)
        # Only inspect metadata here. Loading packed arrays during this scan
        # would read every observation even when every cache can be reused.
        matrix_fresh = set(
            session.execute(
                select(SourceCache.source_ref_id, SourceCache.timestamp_column)
                .join(Source, Source.id == SourceCache.source_ref_id)
                .where(
                    Source.id.in_(list(batch_by_id)),
                    SourceCache.source_ref_id.in_(list(batch_by_id)),
                    SourceCache.timestamp_column.in_(list(groups)),
                    SourceCache.source_transaction_id == table_model.live_transaction_id,
                    SourceCache.mapping_id == mapping_id,
                    SourceCache.entity_id == Source.entity_id,
                    col(SourceCache.tenant_id).is_not_distinct_from(coverage.tenant_id),
                    cache_freshness_clause(SourceCache, Source),
                )
            ).all()
        )
        matrix_checked += len(batch) * len(groups)
        for stamp in groups:
            for source in batch:
                if (source.id, stamp) not in matrix_fresh:
                    matrix_pending_ids[stamp].add(source.id)
                else:
                    matrix_reused += 1
        all_sources.extend(batch)
        cursor = batch[-1].id
        for source in batch:
            session.expunge(source)
        if progress is not None:
            progress("caching_timeline_values", len(all_sources), coverage.source_count)
        if verify_only and checkpoint is not None:
            checkpoint(len(all_sources), coverage.source_count, 0)

    sources_seen = len(all_sources)
    if sources_seen != coverage.source_count:
        raise ValueError("Time-series source count does not match published coverage")

    written = observations = missing = matrix_written = 0
    anything_pending = bool(pending_ids) or any(matrix_pending_ids.values())
    if verify_only and anything_pending:
        raise ValueError(
            "Cache verification found stale or missing values; source rebuilding is disabled"
        )
    if anything_pending:
        # Phase 2: the source file is touched only now, once, and physically
        # sorted by identity -- see mapped_source/_sort_by_identity. Every
        # source's group then becomes a contiguous slice, so a page of 128
        # sources (drawn from this sorted order below, not Source.id order)
        # is a small sequential read instead of scattering across the whole
        # multi-GB file. That matters under a worker's hard memory cap with
        # no swap: scattered reads evict and re-fault the file's OS page
        # cache on every page, turning a linear scan into one that thrashes.
        with ExitStack() as stack:
            table = stack.enter_context(
                mapped_source(
                    session,
                    table_model,
                    columns=columns,
                    identity_columns=identity_columns,
                    progress=progress,
                )
            )
            prepared = {
                stamp: prepare_series(
                    table, table_model, stamp, identity_columns, progress=progress
                )
                for stamp in groups
            }
            # Identity is the sort key the source was physically rewritten by
            # (not any one stamp's timestamp), so every stamp's prepare_series
            # call assigns the SAME group index to the same identity -- the
            # underlying row range for a group doesn't depend on which
            # timestamp column ordered it within that range. One representative
            # stamp's group_of_key is enough to order every source's page.
            representative_stamp = next(iter(groups))
            representative_prepared = prepared[representative_stamp]
            # An empty source table (no rows at all) yields None: nothing has
            # a group, so ordering is moot -- every source renders as its
            # empty-result case regardless of page order.
            group_of_key = {} if representative_prepared is None else representative_prepared[3]

            def sort_key(source):
                index = group_of_key.get(identity_key(source.identity_filter, identity_columns))
                # No matching source rows in this transaction: no file access
                # needed for it either way, so its position among the ordered
                # pages doesn't affect locality. Put it last.
                return len(group_of_key) if index is None else index

            ordered_sources = sorted(all_sources, key=sort_key)

            processed = 0
            for page_start in range(0, len(ordered_sources), _SOURCE_PAGE_SIZE):
                page = ordered_sources[page_start : page_start + _SOURCE_PAGE_SIZE]
                pending = [source for source in page if source.id in pending_ids]
                for stamp, properties in groups.items():
                    matrix_pending = [
                        source for source in page if source.id in matrix_pending_ids[stamp]
                    ]
                    if not pending and not matrix_pending:
                        continue
                    property_starts = range(0, len(properties), 8) if pending else ()
                    for start in property_starts:
                        if progress is not None:
                            progress("caching_timeline_values", processed, coverage.source_count)
                        refs = [
                            SimpleNamespace(
                                **source_property_view(
                                    source, definition, coverage.materialization_run_id
                                ).model_dump(),
                                source_ref_id=source.id,
                                definition_fingerprint=coverage.definition_fingerprint,
                            )
                            for source in pending
                            for definition in properties[start : start + 8]
                        ]
                        result = rebuild_cache_for_refs(
                            session,
                            datatable=table_model,
                            refs=refs,
                            tenant_id=coverage.tenant_id,
                            now=now,
                            table=table,
                            prepared=prepared[stamp],
                        )
                        result.require_complete()
                        written += result.rows_written
                        observations += result.observations
                        missing += result.refs_without_rows
                    matrix_written += rebuild_source_matrix_cache(
                        session,
                        datatable=table_model,
                        sources=matrix_pending,
                        definitions=properties,
                        tenant_id=coverage.tenant_id,
                        now=now,
                        table=table,
                        prepared=prepared[stamp],
                    )
                processed += len(page)
                if checkpoint is not None:
                    checkpoint(processed, coverage.source_count, written)
                if progress is not None:
                    progress("caching_timeline_values", processed, coverage.source_count)
    if progress is not None:
        progress("caching_timeline_values", sources_seen, coverage.source_count)
    return CacheBuildResult(
        rows_written=written,
        observations=observations,
        refs_without_rows=missing,
        refs_checked=sources_seen * len(definitions),
        refs_reused=reused,
        source_transaction_id=table_model.live_transaction_id,
        matrix_rows_written=matrix_written,
        matrix_rows_checked=matrix_checked,
        matrix_rows_reused=matrix_reused,
    )
