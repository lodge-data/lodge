"""One governed page of time-series cohort owners: hydration under current access."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, cast

from sqlmodel import Session

from backend.api.ontology.entity_hydration import hydrate_entity_rows
from backend.modules.ontology.read_model_entity_summaries import ActiveEntitySummary
from backend.modules.ontology.timeseries.summary_page_cache import CohortPages, read_pages
from backend.modules.ontology.timeseries.summary_projection_wait import warming_error
from backend.modules.ontology.timeseries.summary_result_cache import read_cached_cohort_projection


def readable_cohort_page(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    cohort: Any,
    ordered_ids: list[uuid.UUID],
    visible_by_id: dict[uuid.UUID, Any],
) -> tuple[list[ActiveEntitySummary], dict[uuid.UUID, dict[str, Any]]]:
    """Hydrate visible owners under current access: readable summaries and projected rows."""

    hydrated = hydrate_entity_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=ordered_ids,
        view=cohort.view,
        fields=cohort.fields,
        preloaded_summaries=(
            [
                ActiveEntitySummary(
                    id=entity_id,
                    project_id=project_id,
                    entity_type=visible_by_id[entity_id].entity_type,
                    canonical_name=visible_by_id[entity_id].canonical_name,
                    mention_count=visible_by_id[entity_id].mention_count,
                )
                for entity_id in ordered_ids
            ]
            if cohort.view == "summary"
            else None
        ),
        # Cohort entities are supporting identity rows, not avatar-bearing UI
        # cards. Avoid an irrelevant large asset lookup on analytical reads.
        include_avatars=False,
    )
    rows = {uuid.UUID(str(row["id"])): row for row in hydrated}
    # Hydration has already applied the same row-level security and operation
    # boundary used by every entity surface. Reuse those projected rows for the
    # time-series property gate instead of repeating visibility and loading each
    # complete entity JSON document before projecting it again.
    readable = [
        ActiveEntitySummary(
            id=entity_id,
            project_id=project_id,
            entity_type=str(row.get("entity_type") or ""),
            canonical_name=str(row.get("canonical_name") or ""),
            mention_count=int(row.get("mention_count") or 0),
            properties=(
                cast(dict[str, Any], row["properties"])
                if isinstance(row.get("properties"), dict)
                else {}
            ),
        )
        for entity_id in ordered_ids
        if (row := rows.get(entity_id)) is not None
    ]
    return readable, rows


def governed_owner_page(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    cohort: Any,
    owner_ids: list[uuid.UUID],
    limit: int,
    visible_rows: Callable[[list[uuid.UUID]], dict[uuid.UUID, Any]],
) -> tuple[list[ActiveEntitySummary], dict[uuid.UUID, dict[str, Any]], bool]:
    """Walk the owner list until the caller has one visible page and a lookahead."""
    readable: list[ActiveEntitySummary] = []
    entity_rows: dict[uuid.UUID, dict[str, Any]] = {}
    offset, chunk_size = 0, limit + 1
    while offset < len(owner_ids) and len(readable) <= limit:
        chunk = owner_ids[offset : offset + chunk_size]
        offset += len(chunk)
        chunk_size *= 2
        visible = visible_rows(chunk)
        summaries, rows = readable_cohort_page(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            cohort=cohort,
            ordered_ids=[entity_id for entity_id in chunk if entity_id in visible],
            visible_by_id=visible,
        )
        readable.extend(summaries)
        entity_rows.update(rows)
    return readable[:limit], entity_rows, len(readable) > limit


def read_complete_summary_page(
    session: Session,
    context: Any,
    pages: CohortPages,
    owner_ids: list[uuid.UUID],
    page_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Read a complete page, falling back if Redis loses a chunk mid-request."""
    result = read_pages(pages, page_ids)
    if result is not None:
        return result
    fallback = read_cached_cohort_projection(
        context, expected_owner_ids=set(owner_ids), session=session
    )
    if fallback is None or not fallback.fresh:
        raise warming_error()
    return {owner: fallback.summaries[owner] for owner in page_ids}


__all__ = ["governed_owner_page", "read_complete_summary_page", "readable_cohort_page"]
