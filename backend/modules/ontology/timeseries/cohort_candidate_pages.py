"""Read complete, ordered cohort pages from a bounded candidate probe."""

from __future__ import annotations

import logging
import sys
import uuid
from typing import Any, Callable, Sequence

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

logger = logging.getLogger(__name__)


def choose_candidate_strategy(
    session: Session,
    probe: Callable[[Session, bool], tuple[bool, bool, bool]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    filters: Sequence[tuple[str, list[str]]],
    full_page: bool,
    limit: int,
    max_values: int,
) -> tuple[int | None, bool, bool, bool, int | None]:
    """Use a selective governed probe or a broader system candidate page."""
    selected = next(
        (i for i in reversed(range(len(filters))) if len(filters[i][1]) <= max_values), None
    )
    windowed, paged, system = probe(session, full_page)
    strategy = (
        system_filter_selectivity(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            filters=filters,
            limit=limit,
            max_values=max_values,
        )
        if system and filters
        else None
    )
    if strategy is not None and strategy >= 0:
        selected, windowed, paged, system = strategy, False, False, False
    if selected is None and not paged:
        windowed = False
    return selected, windowed, paged, system, strategy


def system_filter_selectivity(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    filters: Sequence[tuple[str, list[str]]],
    limit: int,
    max_values: int,
) -> int | None:
    """Return a selective filter index, -1 for all broad, or None on uncertainty.

    This bounded sample only chooses a candidate strategy. The normal scoped,
    freshness-checked query still applies every filter to every returned row.
    """
    if not filters or any(len(values) > max_values for _, values in filters):
        return None
    try:
        with session.begin_nested():
            for index, (name, values) in enumerate(filters):
                count = session.execute(
                    text("""
                        SELECT count(*) FROM (
                          SELECT 1 FROM entity_timeseries_cache cache
                          JOIN entity_timeseries_source_refs source
                            ON source.id = cache.source_ref_id
                          WHERE source.project_id = :project_id
                            AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                            AND cache.property_name = :name
                            AND cache.value_string && CAST(:values AS text[])
                          LIMIT :sample_limit
                        ) sample
                    """),
                    {
                        "project_id": project_id,
                        "tenant_id": tenant_id,
                        "name": name,
                        "values": values,
                        "sample_limit": limit + 1,
                    },
                ).scalar_one()
                if count <= limit:
                    return index if len(values) <= max_values else None
    except SQLAlchemyError as exc:
        logger.warning("Summary candidate selectivity unavailable (%s)", type(exc).__name__)
        return None
    return -1


def fallback_candidate_branches(
    selected: int | None, filters: list[tuple[str, list[str]]], limit: int
) -> str:
    """Return bounded governed probes for a selected group, if one exists."""
    if selected is None:
        return ""
    branches = []
    for position in range(1, len(filters[selected][1]) + 1):
        value = f"(CAST(:group_values_{selected} AS text[]))[{position}]"
        branches.append(f"""
          (SELECT candidate.source_ref_id FROM entity_timeseries_cache candidate
           JOIN entity_timeseries_source_refs allowed ON allowed.id = candidate.source_ref_id
           WHERE allowed.project_id = :project_id
             AND allowed.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
             AND candidate.property_name = :group_name_{selected}
             AND candidate.value_string IS NOT NULL
             AND {value} = ANY(candidate.value_string)
             AND candidate.value_string && ARRAY[{value}]::text[]
             AND NOT COALESCE((SELECT bool_and(usable) FROM indexed_candidates), false)
           LIMIT {limit + 1})
        """)
    return " UNION ALL " + " UNION ALL ".join(branches)


def window_probes(session: Session, enabled: bool) -> tuple[bool, bool, bool]:
    if not enabled:
        return False, False, False
    # Importing the worker package from an API read registers every actor.
    # A real worker has already loaded its access context during startup.
    worker_context = sys.modules.get("backend.workers.access_context")
    system_scope = bool(worker_context and worker_context.system_access_active())
    system_check = (
        "CASE WHEN has_schema_privilege(current_user, 'lodge_private', 'USAGE') "
        "THEN coalesce(has_function_privilege(current_user, "
        "to_regprocedure(:system), 'EXECUTE'), false) ELSE false END"
        if system_scope
        else "false"
    )
    suffix = (
        "uuid,uuid,text,text[],integer,jsonb,"
        "timestamp without time zone,timestamp without time zone"
    )
    windowed, paged, system = session.execute(
        text(
            "SELECT coalesce(has_function_privilege(current_user, "
            "to_regprocedure(:windowed), 'EXECUTE'), false), "
            "coalesce(has_function_privilege(current_user, "
            "to_regprocedure(:paged), 'EXECUTE'), false), "
            f"{system_check}"
        ),
        {
            "windowed": f"public.lodge_window_timeseries_candidates({suffix})",
            "paged": f"public.lodge_paged_window_timeseries_candidates({suffix},uuid)",
            "system": f"lodge_private.lodge_system_window_timeseries_candidates({suffix},uuid)",
        },
    ).one()
    system = bool(system and system_scope)
    return bool(windowed or system), bool(system or (windowed and paged)), system


def read_candidate_pages(
    session: Session,
    *,
    query: str,
    fallback: str,
    params: dict[str, Any],
    paged: bool,
    retry_filters: str | None = None,
) -> list[Any]:
    """Continue past rejected candidates; fall back when a probe is unusable."""
    original = dict(params)
    rows: list[Any] = []
    while True:
        result = session.execute(text(query), params).all()
        marker = result[0]
        if marker.prefilter_overflow and (not paged or not marker.probe_usable):
            if retry_filters is not None:
                return read_candidate_pages(
                    session,
                    query=query,
                    fallback=fallback,
                    params={**original, "selective_filters": retry_filters},
                    paged=paged,
                )
            return list(session.execute(text(fallback), original).all())
        rows.extend(row for row in result if row.source_ref_id is not None)
        if len(rows) >= original["source_limit"] or not marker.prefilter_overflow:
            return rows
        cursor = marker.candidate_cursor
        if cursor is None or cursor == params["candidate_after"]:
            raise RuntimeError("Cohort candidate pagination did not advance.")
        params["candidate_after"] = cursor
        params["source_id_after"] = cursor
        params["source_limit"] = original["source_limit"] - len(rows)
