"""Indexed discovery and aggregation for bounded time-series cohorts."""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timezone
from typing import Any, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql
from backend.modules.ontology.timeseries.cohort_candidate_pages import (
    choose_candidate_strategy,
    fallback_candidate_branches,
    read_candidate_pages,
    window_probes,
)
from backend.modules.ontology.timeseries.cohort_execution import (
    build_cohort_jobs,
    execute_cohort_jobs,
)
from backend.modules.ontology.timeseries.cohort_identity import canonical_owners
from backend.modules.ontology.timeseries.cohort_limits import (
    InvalidCohortShape,
    validate_cohort_group_filters,
)
from backend.modules.ontology.timeseries.cohort_queries import (
    INCOMPLETE_COHORT_INPUTS_QUERY,
)
from backend.modules.ontology.timeseries.cohort_queries import (
    OVERLAPPING_COHORT_SUMMARY_QUERY as _COHORT_SUMMARY_QUERY,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest

MAX_COHORT_SOURCES = 25_000
MAX_SELECTIVE_CANDIDATES = 256
MAX_SELECTIVE_VALUES = 8
COHORT_QUERY_CHUNK_SIZE = 250
# Per-request cap; cohort_execution also enforces one process-wide child-session
# budget derived from the configured API pool and reserves middleware headroom.
MAX_COHORT_QUERY_WORKERS = 4


@dataclass(frozen=True)
class CohortSource:
    source_ref_id: uuid.UUID
    source_entity_id: uuid.UUID
    owner_id: uuid.UUID


def discover_cached_cohort_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    request: HistorySummaryRequest,
    property_names: Sequence[str],
    group_filters: dict[str, list[str]],
    source_id_after: uuid.UUID | None = None,
    source_limit: int | None = None,
    integrity_proof: Any | None = None,
) -> list[CohortSource]:
    """Find normalized cache buckets overlapping a bounded summary cohort.

    The coverage marker, definition fingerprint, live source transaction and
    cache freshness are all checked here. This is a complete published-cache
    read, not a scan of an implementation-side materialized app table.

    The default call preserves the foreground safety cap. Background callers
    can pass a bounded ``source_limit`` and the last source id from the prior
    page to walk the complete result set with keyset pagination.
    """

    validate_cohort_group_filters(group_filters, request.group_by)
    if source_limit is not None and not 1 <= source_limit <= MAX_COHORT_SOURCES:
        raise ValueError(f"A cohort source page requires 1-{MAX_COHORT_SOURCES} sources.")

    if integrity_proof is None:
        _assert_complete_normalized_coverage(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            branch_id=current_project_branch_id(),
            property_names=property_names,
        )
    else:
        from backend.modules.ontology.timeseries.summary_integrity import assert_valid

        assert_valid(
            session,
            integrity_proof,
            project_id=project_id,
            tenant_id=tenant_id,
            branch_id=current_project_branch_id(),
            property_names=property_names,
        )

    joins: list[str] = []
    params: dict[str, Any] = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "current_project_branch_id": current_project_branch_id(),
        "anchor_property": request.anchor_property,
        "start": _naive_utc(request.start),
        "end": _naive_utc(request.end),
        "source_id_after": source_id_after,
        "source_limit": source_limit or MAX_COHORT_SOURCES + 1,
    }
    filters = sorted(group_filters.items())
    for index, (property_name, values) in enumerate(filters):
        joins.append(
            f"""
            JOIN entity_timeseries_cache cohort_group_{index}
              ON cohort_group_{index}.source_ref_id = source.id
             AND cohort_group_{index}.property_name = :group_name_{index}
             AND cohort_group_{index}.source_transaction_id = datatable.live_transaction_id
             AND {cache_freshness_sql(f"cohort_group_{index}", "source")}
             AND cohort_group_{index}.value_string && CAST(:group_values_{index} AS text[])
            """
        )
        params[f"group_name_{index}"] = property_name
        params[f"group_values_{index}"] = values

    selected, windowed, paged, system, strategy = choose_candidate_strategy(
        session,
        window_probes,
        project_id,
        tenant_id,
        filters,
        source_limit == MAX_COHORT_SOURCES,
        MAX_SELECTIVE_CANDIDATES,
        MAX_SELECTIVE_VALUES,
    )
    wide = windowed or (
        (source_limit is None or source_limit >= MAX_SELECTIVE_CANDIDATES)
        and any(len(values) > MAX_SELECTIVE_VALUES for _, values in filters)
    )
    candidate_bound = MAX_COHORT_SOURCES if wide else MAX_SELECTIVE_CANDIDATES
    # If the security guard disables the indexed probe, keep the ordinary RLS
    # probe small and use the complete query on overflow.
    effective_bound = (
        f"(CASE WHEN COALESCE((SELECT bool_and(usable) FROM indexed_candidates), false) "
        f"THEN {candidate_bound} ELSE {MAX_SELECTIVE_CANDIDATES} END)"
        if wide
        else str(MAX_SELECTIVE_CANDIDATES)
    )
    candidate_function = (
        "lodge_system_window_timeseries_candidates"
        if system
        else "lodge_paged_window_timeseries_candidates"
        if paged
        else "lodge_window_timeseries_candidates"
        if windowed
        else "lodge_filtered_timeseries_candidates"
        if wide
        else "lodge_indexed_timeseries_candidates"
    )
    source_from = """FROM entity_timeseries_cache anchor
            JOIN entity_timeseries_source_refs source ON source.id = anchor.source_ref_id"""
    if selected is not None or paged:
        filter_argument = ""
        if wide:
            params["selective_filters"] = json.dumps(
                {}
                if system and strategy == -1
                else {
                    name: values
                    for index, (name, values) in enumerate(filters)
                    if windowed or index != selected
                }
            )
            filter_argument = ", CAST(:selective_filters AS jsonb)"
        if windowed:
            filter_argument += ", :start, :end"
        if paged:
            params["candidate_after"] = source_id_after
            filter_argument += ", :candidate_after"
        candidate_property = ":anchor_property" if windowed else f":group_name_{selected}"
        candidate_values = (
            f":group_values_{selected}" if selected is not None else ":unfiltered_values"
        )
        if selected is None:
            params["unfiltered_values"] = []
        branches = fallback_candidate_branches(selected, filters, MAX_SELECTIVE_CANDIDATES)
        page_order = "ORDER BY source_ref_id" if paged else ""
        page_condition = (
            " OR COALESCE((SELECT bool_and(usable) FROM indexed_candidates), false)"
            if paged
            else ""
        )
        page_limit = f"ORDER BY source_ref_id LIMIT {candidate_bound}" if paged else ""
        candidate_schema = "lodge_private" if system else "public"
        candidate_ctes = f"""
            WITH indexed_candidates AS MATERIALIZED (
              SELECT * FROM {candidate_schema}.{candidate_function}(
                :project_id, :tenant_id, {candidate_property},
                CAST({candidate_values} AS text[]), {candidate_bound + 1}{filter_argument})
            ), prefilter AS MATERIALIZED (
              SELECT DISTINCT source_ref_id FROM (
                (SELECT source_ref_id FROM indexed_candidates
                 WHERE usable AND source_ref_id IS NOT NULL)
                {branches}
              ) matches
              {page_order}
              LIMIT {candidate_bound + 1}
            ), candidate_ids AS MATERIALIZED (
              SELECT source_ref_id AS id FROM prefilter
              WHERE (SELECT count(*) FROM prefilter) <= {effective_bound}{page_condition}
              {page_limit}
            )
        """
        candidate_from = """FROM candidate_ids candidate
            JOIN entity_timeseries_source_refs source ON source.id = candidate.id
            JOIN entity_timeseries_cache anchor ON source.id = anchor.source_ref_id"""

    query = f"""
            SELECT DISTINCT __SOURCE_FIELDS__
            __SOURCE_FROM__
            JOIN data_tables datatable ON datatable.id = source.datatable_id
            JOIN entity_timeseries_property_definitions definition
              ON definition.mapping_id = source.mapping_id
             AND {
        same_scope_sql(
            "definition.project_branch_id",
            "source.project_branch_id",
            left_table="entity_timeseries_property_definitions",
            right_table="entity_timeseries_source_refs",
        )
    }
             AND definition.definition_fingerprint = source.definition_fingerprint
             AND definition.property_name = :anchor_property
            JOIN tabular_ontology_mappings mapping ON mapping.id = source.mapping_id
            JOIN entity_timeseries_source_ref_coverage coverage
              ON coverage.mapping_id = source.mapping_id
             AND {
        same_scope_sql(
            "coverage.project_branch_id",
            "source.project_branch_id",
            left_table="entity_timeseries_source_ref_coverage",
            right_table="entity_timeseries_source_refs",
        )
    }
             AND coverage.definition_fingerprint = source.definition_fingerprint
             AND coverage.materialization_run_id IS NOT NULL
            __GROUP_JOINS__
            WHERE anchor.property_name = :anchor_property
              AND anchor.source_transaction_id = datatable.live_transaction_id
              AND mapping.status = 'active'
              AND definition.project_id = :project_id
              AND definition.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
              AND ({main_owned_sql("definition", table="entity_timeseries_property_definitions")}
                   OR {
        branch_owned_sql(
            "definition",
            param="current_project_branch_id",
            table="entity_timeseries_property_definitions",
        )
    })
              AND source.project_id = :project_id
              AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
              AND (:source_id_after IS NULL
                   OR source.id > CAST(:source_id_after AS uuid))
              AND datatable.archived_at IS NULL
              AND {cache_freshness_sql("anchor", "source")}
              AND cardinality(array_remove(anchor.observed_at, NULL)) > 0
              AND (array_remove(anchor.observed_at, NULL))[
                    cardinality(array_remove(anchor.observed_at, NULL))
                  ] >= :start
              AND (array_remove(anchor.observed_at, NULL))[1] <= :end
              AND NOT (
                {main_owned_sql("source", table="entity_timeseries_source_refs")}
                AND :current_project_branch_id IS NOT NULL
                AND EXISTS (
                  SELECT 1 FROM entity_timeseries_source_ref_coverage branch_coverage
                  WHERE branch_coverage.mapping_id = source.mapping_id
                    AND {
        branch_owned_sql(
            "branch_coverage",
            param="current_project_branch_id",
            table="entity_timeseries_source_ref_coverage",
        )
    }
                    AND branch_coverage.materialization_run_id IS NOT NULL
                )
              )
            """
    group_joins = "".join(joins)
    result_fields = "source.id AS source_ref_id, source.entity_id"
    complete_query = query.replace("__SOURCE_FIELDS__", result_fields).replace(
        "__GROUP_JOINS__", group_joins
    )
    if selected is None and not paged:
        query = complete_query.replace("__SOURCE_FROM__", source_from)
        query += " ORDER BY source.id LIMIT :source_limit"
        rows = session.execute(text(query), params).all()
    else:
        # Bound the governed source and anchor join before joining each group
        # cache. The planner no longer has to reorder all of their RLS-expanded
        # joins together, and every group still checks its own access and freshness.
        scoped_fields = (
            "source.id, source.entity_id, source.definition_fingerprint, "
            "source.updated_at, source.identity_filter_key, datatable.live_transaction_id"
        )
        narrow = (
            query.replace("__SOURCE_FIELDS__", scoped_fields)
            .replace("__SOURCE_FROM__", candidate_from)
            .replace("__GROUP_JOINS__", "")
        )
        anchor_filter = next(
            (i for i, (name, _) in enumerate(filters) if name == request.anchor_property), None
        )
        if anchor_filter is not None:
            narrow += f" AND anchor.value_string && CAST(:group_values_{anchor_filter} AS text[])"
        scoped_groups = "".join(join for i, join in enumerate(joins) if i != anchor_filter).replace(
            "datatable.live_transaction_id", "source.live_transaction_id"
        )
        fallback = complete_query.replace("__SOURCE_FROM__", source_from)
        # Plan the full RLS fallback only when the bounded probe cannot page.
        # The marker and narrowed rows share the same statement snapshot.
        unavailable = (
            " OR NOT COALESCE((SELECT bool_and(usable) FROM indexed_candidates), false)"
            if selected is None
            else ""
        )
        query = f"""{candidate_ctes}
            SELECT (SELECT count(*) FROM prefilter) > {effective_bound}{unavailable}
                     AS prefilter_overflow,
                   COALESCE((SELECT bool_and(usable) FROM indexed_candidates), false)
                     AS probe_usable,
                   (SELECT id FROM candidate_ids ORDER BY id DESC LIMIT 1) AS candidate_cursor,
                   results.source_ref_id, results.entity_id
            FROM (SELECT 1) marker
            LEFT JOIN LATERAL (
              WITH scoped_sources AS MATERIALIZED (
                {narrow} AND ((SELECT count(*) FROM prefilter) <= {effective_bound}
                              {page_condition})
              )
              SELECT DISTINCT {result_fields}
              FROM scoped_sources source
              {scoped_groups}
              ORDER BY source.id LIMIT :source_limit
            ) results ON true
            ORDER BY results.source_ref_id
        """
        rows = read_candidate_pages(
            session,
            query=query,
            fallback=fallback + " ORDER BY source.id LIMIT :source_limit",
            params=params,
            paged=bool(paged),
            retry_filters=json.dumps(dict(filters)) if system and strategy == -1 else None,
        )
    if source_limit is None and len(rows) > MAX_COHORT_SOURCES:
        raise ValueError(
            f"Cohort source coverage exceeds {MAX_COHORT_SOURCES}; narrow its window or filters."
        )
    owners = canonical_owners(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        source_entity_ids=[row.entity_id for row in rows],
    )
    return [
        CohortSource(
            source_ref_id=row.source_ref_id,
            source_entity_id=row.entity_id,
            owner_id=owners.get(row.entity_id, row.entity_id),
        )
        for row in rows
    ]


def summarize_cached_cohort(
    session: Session,
    *,
    sources: Sequence[CohortSource],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
    request: HistorySummaryRequest,
    group_filters: dict[str, list[str]],
    denied_source_fields: Sequence[str] | None = None,
    chunk_size: int | None = None,
    max_workers: int = MAX_COHORT_QUERY_WORKERS,
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Aggregate selected normalized source buckets directly in PostgreSQL."""

    if chunk_size is not None and chunk_size < 1:
        raise ValueError("Cohort chunk size must be positive.")
    if not sources:
        return {}
    jobs = build_cohort_jobs(
        session,
        sources=sources,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=property_names,
        overlap_query=_COHORT_SUMMARY_QUERY,
        chunk_size=COHORT_QUERY_CHUNK_SIZE if chunk_size is None else chunk_size,
        allow_matrix=not denied_source_fields,
    )
    rows = execute_cohort_jobs(
        session,
        jobs=jobs,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=property_names,
        request=request,
        max_workers=max_workers,
        denied_source_fields=denied_source_fields,
    )
    result: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for raw in rows:
        if any(raw["group"].get(name) not in values for name, values in group_filters.items()):
            continue
        values = raw["values"]
        for stats in values.values():
            numbers = stats.pop("numbers")
            if numbers:
                total = math.fsum(numbers)
                if not math.isfinite(total):
                    raise ValueError("Numeric summary exceeds the finite number range.")
                stats["sum"] = total
                stats["mean"] = total / len(numbers)
            elif any(
                value is not None and not math.isfinite(value)
                for value in (stats.get("sum"), stats.get("mean"))
            ):
                raise ValueError("Numeric summary exceeds the finite number range.")
        result.setdefault(uuid.UUID(str(raw["owner_id"])), []).append(
            {
                **({"window": raw["window"]} if raw.get("window") is not None else {}),
                "group": raw["group"],
                "observation_count": raw["observation_count"],
                "timestamps": [_iso_utc(stamp) for stamp in raw["timestamps"]],
                "values": values,
            }
        )
    return result


def _assert_complete_normalized_coverage(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    property_names: Sequence[str],
) -> None:
    """Refuse a cohort response when a complete set-based read is impossible."""

    incomplete = session.execute(
        INCOMPLETE_COHORT_INPUTS_QUERY,
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "branch_id": branch_id,
            "property_names": list(dict.fromkeys(property_names)),
            "skip_observations": False,
            "admitted_mapping_ids": None,
        },
    ).scalar_one()
    if incomplete:
        raise ValueError(
            "Cohort summaries require complete normalized time-series coverage; "
            "publish or rebuild the affected mapping first."
        )


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _iso_utc(value: datetime | str) -> str:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    aware = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    return aware.isoformat()


__all__ = [
    "CohortSource",
    "InvalidCohortShape",
    "discover_cached_cohort_sources",
    "summarize_cached_cohort",
    "validate_cohort_group_filters",
]
