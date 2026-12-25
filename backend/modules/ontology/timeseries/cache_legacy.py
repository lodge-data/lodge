"""Bounded cache repair for mappings with legacy property references."""

from __future__ import annotations

from contextlib import ExitStack

from sqlalchemy import and_, select, tuple_
from sqlmodel import col

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesPropertyRef,
)
from backend.modules.ontology.timeseries.cache_source import identity_key

#: Batch size for the metadata-only scan (freshness + contract checks) and
#: for the actual processing page. No source-file I/O happens in the scan,
#: so it could be larger, but refs (not rows) are the unit here and a
#: mapping's ref count per property chunk is already bounded.
_REF_PAGE_SIZE = 1_000


def rebuild_legacy_cache(
    session, *, mapping_id, tenant_id, now, property_chunk=8, checkpoint=None, progress=None
):
    from backend.modules.ontology.timeseries.cache_source import mapped_source, prepare_series
    from backend.modules.ontology.timeseries.cache_write import (
        CacheBuildResult,
        rebuild_cache_for_refs,
    )

    if property_chunk < 1:
        raise ValueError("property_chunk must be positive")
    scope = and_(
        col(EntityTimeSeriesPropertyRef.mapping_id) == mapping_id,
        exact_branch_scope_clause(EntityTimeSeriesPropertyRef),
    )
    properties = list(
        session.execute(
            select(col(EntityTimeSeriesPropertyRef.property_name))
            .where(scope)
            .distinct()
            .order_by(col(EntityTimeSeriesPropertyRef.property_name))
        ).scalars()
    )
    if not properties:
        return CacheBuildResult(0, 0, 0)
    sample = (
        session.execute(select(EntityTimeSeriesPropertyRef).where(scope).limit(1)).scalars().first()
    )
    if sample is None:
        return CacheBuildResult(0, 0, 0)
    datatable = session.get(DataTable, sample.datatable_id)
    if datatable is None or datatable.archived_at is not None:
        raise ValueError("Cache source table is unavailable")
    if datatable.project_id != sample.project_id or datatable.tenant_id != sample.tenant_id:
        raise ValueError("Cache source does not match the ref scope")
    if tenant_id is not None and tenant_id != datatable.tenant_id:
        raise ValueError("Cache tenant does not match the source")
    tenant_id = datatable.tenant_id
    datatable = DataTable(**datatable.model_dump())
    all_columns = list(
        session.execute(
            select(col(EntityTimeSeriesPropertyRef.value_column)).where(scope).distinct()
        ).scalars()
    )
    identity_columns = sorted((sample.identity_filter or {}).keys())
    timestamp_column = sample.timestamp_column
    needed = list(dict.fromkeys([timestamp_column, *identity_columns, *all_columns]))
    written = observed = missing = processed = reused = 0
    # Acquired (sorted) at most once for the whole mapping -- every property
    # chunk below shares the same source, identity columns and timestamp
    # column, so one sort serves every chunk's paging.
    table = prepared = group_of_key = None
    with ExitStack() as stack:
        for start in range(0, len(properties), property_chunk):
            names = properties[start : start + property_chunk]

            # Phase 1: metadata-only scan for this property chunk (contract
            # checks + freshness). No source-file I/O -- cheap even for a
            # property chunk with many thousands of refs -- so it runs in
            # full before the (possibly multi-GB) source is ever touched.
            all_refs: list = []
            pending_ids: set = set()
            cursor = None
            while True:
                page_query = (
                    select(EntityTimeSeriesPropertyRef)
                    .where(
                        scope,
                        col(EntityTimeSeriesPropertyRef.property_name).in_(names),
                    )
                    .order_by(
                        col(EntityTimeSeriesPropertyRef.property_name),
                        col(EntityTimeSeriesPropertyRef.id),
                    )
                )
                if cursor is not None:
                    page_query = page_query.where(
                        tuple_(
                            col(EntityTimeSeriesPropertyRef.property_name),
                            col(EntityTimeSeriesPropertyRef.id),
                        )
                        > cursor
                    )
                refs = list(session.execute(page_query.limit(_REF_PAGE_SIZE)).scalars())
                if not refs:
                    break
                if any(
                    ref.datatable_id != datatable.id
                    or ref.project_id != datatable.project_id
                    or ref.tenant_id != tenant_id
                    or ref.timestamp_column != timestamp_column
                    or sorted((ref.identity_filter or {}).keys()) != identity_columns
                    for ref in refs
                ):
                    raise ValueError("Incompatible time-series refs in cache build")
                fresh = (
                    set(
                        session.execute(
                            select(col(EntityTimeSeriesCache.ref_id))
                            .join(
                                EntityTimeSeriesPropertyRef,
                                col(EntityTimeSeriesPropertyRef.id)
                                == col(EntityTimeSeriesCache.ref_id),
                            )
                            .where(
                                col(EntityTimeSeriesCache.ref_id).in_([ref.id for ref in refs]),
                                col(EntityTimeSeriesCache.source_transaction_id)
                                == datatable.live_transaction_id,
                                col(EntityTimeSeriesCache.updated_at)
                                >= col(EntityTimeSeriesPropertyRef.updated_at),
                                col(EntityTimeSeriesCache.entity_id)
                                == col(EntityTimeSeriesPropertyRef.entity_id),
                                col(EntityTimeSeriesCache.mapping_id) == mapping_id,
                                col(EntityTimeSeriesCache.property_name)
                                == col(EntityTimeSeriesPropertyRef.property_name),
                                col(EntityTimeSeriesCache.value_type)
                                == col(EntityTimeSeriesPropertyRef.value_type),
                                col(EntityTimeSeriesCache.tenant_id).is_not_distinct_from(
                                    tenant_id
                                ),
                            )
                        ).scalars()
                    )
                    if datatable.live_transaction_id is not None
                    else set()
                )
                for ref in refs:
                    if ref.id not in fresh:
                        pending_ids.add(ref.id)
                reused += len(fresh)
                all_refs.extend(refs)
                cursor = (refs[-1].property_name, refs[-1].id)
                for ref in refs:
                    session.expunge(ref)

            if not pending_ids:
                processed += len(all_refs)
                if checkpoint is not None:
                    checkpoint(processed, None, written)
                if progress is not None:
                    progress("caching_timeline_values", processed, None)
                continue

            # Phase 2: the source is acquired (sorted by identity) only once
            # something is pending, and pending refs are paged in that
            # sorted (file) order instead of (property_name, ref.id) order --
            # see cache_normalized.rebuild_normalized_cache for the same
            # restructuring and why: Source.id/ref.id order has no
            # relationship to physical file position, so a page drawn in
            # that order scatters across the whole multi-GB source, which
            # thrashes a memory-capped worker's OS page cache.
            if table is None:
                table = stack.enter_context(
                    mapped_source(
                        session,
                        datatable,
                        columns=needed,
                        identity_columns=identity_columns,
                        progress=progress,
                    )
                )
                prepared = prepare_series(
                    table, datatable, timestamp_column, identity_columns, progress=progress
                )
                group_of_key = {} if prepared is None else prepared[3]

            def sort_key(ref):
                index = group_of_key.get(identity_key(ref.identity_filter, identity_columns))
                return len(group_of_key) if index is None else index

            pending_refs = sorted(
                (ref for ref in all_refs if ref.id in pending_ids), key=sort_key
            )
            for page_start in range(0, len(pending_refs), _REF_PAGE_SIZE):
                page = pending_refs[page_start : page_start + _REF_PAGE_SIZE]
                result = rebuild_cache_for_refs(
                    session,
                    datatable=datatable,
                    refs=page,
                    tenant_id=tenant_id,
                    now=now,
                    table=table,
                    prepared=prepared,
                )
                result.require_complete()
                written += result.rows_written
                observed += result.observations
                missing += result.refs_without_rows
                processed += len(page)
                if checkpoint is not None:
                    checkpoint(processed, None, written)
                if progress is not None:
                    progress("caching_timeline_values", processed, None)
            processed += len(all_refs) - len(pending_refs)
    return CacheBuildResult(
        written, observed, missing, processed, reused, datatable.live_transaction_id
    )
